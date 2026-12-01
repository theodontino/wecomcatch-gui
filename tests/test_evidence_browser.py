"""Synthetic regression coverage for complete archive evidence browsing."""

import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from wecomcatch import gui_api
from wecomcatch.database import SCHEMA
from wecomcatch.evidence_browser import EvidenceService, register_evidence_routes


class EvidenceBrowserTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "synthetic.sqlite3"
        self.db = sqlite3.connect(self.path)
        self.addCleanup(self.db.close)
        self.db.executescript(SCHEMA)
        app = FastAPI()
        register_evidence_routes(app, lambda: self.path)
        self.client = TestClient(app)
        self.addCleanup(self.client.close)

    def conversation(self, identifier, title="Synthetic", subtitle="", filtered=0):
        self.db.execute(
            "INSERT INTO conversation_registry VALUES (?, ?, ?, ?)",
            (identifier, "synthetic", "2026-01-01", filtered),
        )
        self.db.execute(
            """INSERT INTO conversation_observations
            (scan_id,registry_id,observed_title,observed_subtitle,observed_at)
            VALUES ('synthetic',?,?,?,'2026-01-01')""",
            (identifier, title, subtitle),
        )
        self.db.commit()

    def message(
        self,
        identifier,
        conversation_id,
        content="Synthetic",
        sent_at=None,
        direction="incoming",
        sequence=0,
        message_type="text",
    ):
        self.db.execute(
            """INSERT INTO messages
            (id,conversation_id,content,sent_at,direction,sequence_order,message_type,created_at)
            VALUES (?,?,?,?,?,?,?,'2026-01-01')""",
            (identifier, conversation_id, content, sent_at, direction, sequence, message_type),
        )
        self.db.commit()

    def conversations(self, **params):
        response = self.client.get("/api/v1/evidence/conversations", params=params)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def messages(self, conversation_id="context", **params):
        response = self.client.get(
            f"/api/v1/evidence/conversations/{conversation_id}/messages",
            params=params,
        )
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def test_full_archive_search_beyond_first_250_and_conversation_pagination(self):
        chemistry = set(range(36)) | set(range(300, 334))
        for index in range(589):
            identifier = f"synthetic-{index:03}"
            self.conversation(identifier, "Chemistry" if index in chemistry else "Other")
            self.message(f"message-{index:03}", identifier)
        first = self.conversations(limit=250)
        self.assertEqual(first["total"], 589)
        self.assertEqual(first["nextOffset"], 250)
        self.assertEqual(
            sum(item["conversation"]["title"] == "Chemistry" for item in first["items"]), 36
        )
        result = self.conversations(query="cHeMiStRy")
        self.assertEqual(result["total"], 70)
        self.assertEqual(len(result["items"]), 70)
        self.assertTrue(all(item["matchCount"] == 1 for item in result["items"]))
        second, third = self.conversations(offset=250), self.conversations(offset=500)
        all_ids = [
            item["conversation"]["id"] for page in (first, second, third) for item in page["items"]
        ]
        self.assertEqual(len(set(all_ids)), 589)
        self.assertEqual(all_ids, sorted(all_ids))
        self.assertIsNone(third["nextOffset"])

    def test_321_messages_keep_context_and_highlights_across_pages(self):
        self.conversation("context")
        for index in range(321):
            self.message(
                f"message-{index:03}",
                "context",
                "Needle" if index == 310 else "Context",
                sequence=index,
            )
        self.assertEqual(
            self.conversations(query="needle")["items"][0]["firstMessageId"], "message-310"
        )
        first = self.messages(query="needle")
        second = self.messages(query="needle", offset=first["nextOffset"])
        self.assertEqual(first["total"], 321)
        self.assertEqual(first["nextOffset"], 300)
        self.assertIsNone(second["nextOffset"])
        self.assertEqual(first["matchingMessageIds"], ["message-310"])
        self.assertEqual(second["matchingMessageIds"], ["message-310"])
        ids = [item["id"] for page in (first, second) for item in page["items"]]
        self.assertEqual(ids, [f"message-{index:03}" for index in range(321)])
        self.assertEqual(
            set(first["items"][0]),
            {
                "id",
                "sent_at",
                "time_context",
                "sender",
                "direction",
                "message_type",
                "content",
                "confidence",
            },
        )

    def test_inclusive_encoded_calendar_dates_and_null_dates(self):
        self.conversation("context", "Chemistry")
        entries = [
            ("before", "2026-01-01T23:59:59-12:00"),
            ("start", "2026-01-02T00:00:00+14:00"),
            ("end", "2026-01-03T23:59:59-12:00"),
            ("after", "2026-01-04T00:00:00+14:00"),
            ("unknown", None),
        ]
        for index, (identifier, sent_at) in enumerate(entries):
            self.message(identifier, "context", "Date evidence", sent_at, sequence=index)
        params = {"startDate": "2026-01-02", "endDate": "2026-01-03"}
        result = self.conversations(**params)
        self.assertEqual(result["items"][0]["matchCount"], 2)
        self.assertEqual(result["items"][0]["firstMessageId"], "start")
        self.assertEqual(self.messages(**params)["matchingMessageIds"], ["start", "end"])
        self.assertEqual(len(self.messages(**params)["items"]), 5)
        self.assertEqual(self.conversations(query="chemistry", **params)["total"], 1)
        self.assertEqual(self.conversations(startDate="2027-01-01")["total"], 0)
        self.assertEqual(
            self.messages(endDate="2026-01-02")["matchingMessageIds"], ["before", "start"]
        )

    def test_invalid_date_and_order_are_safe_structured_400(self):
        for params in (
            {"startDate": "2026-02-30"},
            {"endDate": "20260102"},
            {"startDate": "2026-02-01", "endDate": "2026-01-01"},
            {"startDate": "private-content"},
        ):
            for url in (
                "/api/v1/evidence/conversations",
                "/api/v1/evidence/conversations/context/messages",
            ):
                response = self.client.get(url, params=params)
                self.assertEqual(response.status_code, 400)
                self.assertIn(
                    response.json()["detail"]["code"],
                    {"evidence_invalid_date", "evidence_invalid_date_range"},
                )
                self.assertNotIn("private-content", response.text)

    def test_literal_wildcards_unicode_and_sql_quotes(self):
        self.conversation("title", "Literal 100%_ Straße")
        self.conversation("body", "Other")
        self.message("body-message", "body", "Literal 100%_ STRASSE")
        self.conversation("decoy", "100abc")
        self.message("decoy-message", "decoy", "100abc")
        for query in ("100%_", "strasse"):
            self.assertEqual(self.conversations(query=query)["total"], 2)
        self.assertEqual(self.conversations(query="' OR 1=1 --")["total"], 0)
        self.assertEqual(self.conversations(query="_")["total"], 2)

    def test_unknown_direction_is_conservative_full_context_and_unchanged(self):
        self.conversation("context")
        self.message("known", "context", "Needle", "2026-01-02", sequence=0)
        self.message("unknown", "context", "Other", None, direction=None, sequence=1)
        self.message("invalid", "context", "Other", None, direction="legacy", sequence=2)
        self.message(
            "nontext", "context", "Other", None, direction=None, sequence=3, message_type="image"
        )
        before = self.db.execute("SELECT id,direction FROM messages ORDER BY rowid").fetchall()
        result = self.messages(query="needle", startDate="2026-01-02", limit=1)
        self.assertEqual(result["unknownDirectionCount"], 2)
        self.assertEqual(result["replyAssessment"], "manual_review")
        conversation = self.conversations(query="needle")["items"][0]
        self.assertEqual(conversation["unknownDirectionCount"], 2)
        self.assertEqual(conversation["replyAssessment"], "manual_review")
        self.assertEqual(self.messages(offset=1)["items"][0]["direction"], "unknown")
        self.assertEqual(
            before, self.db.execute("SELECT id,direction FROM messages ORDER BY rowid").fetchall()
        )

    def test_empty_missing_filtered_and_stable_tied_message_order(self):
        self.assertEqual(
            self.conversations(), {"items": [], "total": 0, "offset": 0, "nextOffset": None}
        )
        self.conversation("context", "Empty title", "Empty subtitle")
        self.conversation("filtered", "Empty title", filtered=1)
        self.message("filtered-message", "filtered", "Hidden")
        empty = self.messages()
        self.assertEqual(empty["total"], 0)
        self.assertEqual(empty["replyAssessment"], "unverified")
        self.assertEqual(self.conversations(query="subtitle")["total"], 1)
        self.assertEqual(self.conversations(startDate="2026-01-01")["total"], 0)
        for identifier in ("filtered", "missing"):
            response = self.client.get(f"/api/v1/evidence/conversations/{identifier}/messages")
            self.assertEqual(response.status_code, 404)
        for identifier in ("z", "a", "m"):
            self.message(identifier, "context", sequence=1)
        ids = [self.messages(limit=1, offset=index)["items"][0]["id"] for index in range(3)]
        self.assertEqual(ids, ["z", "a", "m"])
        self.assertEqual(self.messages(offset=30)["items"], [])
        self.assertIsNone(self.conversations(offset=30)["nextOffset"])

    def test_display_count_uses_existing_messages_even_with_stale_archive_state(self):
        self.conversation("context")
        self.message("message-1", "context", "Needle", sequence=1)
        self.message("message-2", "context", "Context", sequence=2)
        self.db.execute(
            """INSERT INTO conversation_archive_log
            (registry_id, archive_status, message_count, transitioned_at)
            VALUES ('context', 'pending', 0, '2026-01-01')"""
        )
        self.db.commit()
        # Pending archive state can retain zero even though older messages exist.
        self.assertEqual(
            self.db.execute("SELECT message_count FROM conversation_current_state").fetchone()[0],
            0,
        )
        item = self.conversations(query="Needle")["items"][0]
        self.assertEqual(item["conversation"]["message_count"], 2)
        self.assertEqual(item["matchCount"], 1)

    def test_packet_shared_service_context_and_no_database_mutation(self):
        self.conversation("context", "Synthetic review")
        for index in range(12):
            self.message(
                f"message-{index:03}",
                "context",
                "Needle" if index in (3, 5) else "Context",
                "2026-01-02",
                direction=None if index == 0 else "incoming",
                sequence=index,
            )
        before = self.path.read_bytes()
        packet = EvidenceService(lambda: self.path).packet("context", query="needle")
        response = self.client.get(
            "/api/v1/evidence/conversations/context/packet", params={"query": "needle"}
        )
        self.assertEqual(response.json(), packet)
        self.assertEqual(packet["matchMessageIds"], ["message-003", "message-005"])
        self.assertEqual(
            [m["id"] for m in packet["selectedContext"]], [f"message-{i:03}" for i in range(1, 8)]
        )
        self.assertEqual(packet["unknownDirectionCount"], 1)
        self.assertTrue(packet["manualReview"])
        self.assertEqual(packet["replyAssessment"], "manual_review")
        self.assertFalse(packet["truncated"])
        self.assertIn("待回复/行动项需人工确认", packet["markdown"])
        self.assertEqual(before, self.path.read_bytes())
        self.assertEqual(
            packet, EvidenceService(lambda: self.path).packet("context", query="needle")
        )

    def test_packet_title_match_is_capped_and_dates_are_shared(self):
        self.conversation("context", "Needle")
        for index in range(240):
            self.message(f"message-{index:03}", "context", sent_at="2026-01-02", sequence=index)
        packet = EvidenceService(lambda: self.path).packet("context", query="needle")
        self.assertEqual(packet["matchCount"], 240)
        self.assertEqual(len(packet["matchMessageIds"]), 200)
        self.assertEqual(len(packet["selectedContext"]), 202)
        self.assertTrue(packet["truncated"])
        empty = EvidenceService(lambda: self.path).packet(
            "context", query="needle", startDate="2027-01-01"
        )
        self.assertEqual(empty["selectedContext"], [])
        self.assertEqual(empty["matchCount"], 0)
        response = self.client.get("/api/v1/evidence/conversations/context/packet?startDate=bad")
        self.assertEqual(response.status_code, 400)

    def test_status_actual_counts_freshness_and_missing_archive_safe(self):
        self.conversation("context")
        self.conversation("filtered", filtered=1)
        self.message("visible", "context", sent_at="2026-01-02", direction=None)
        self.message("hidden", "filtered")
        status = self.client.get("/api/v1/evidence/status").json()
        self.assertEqual(status["conversationCount"], 1)
        self.assertEqual(status["messageCount"], 1)
        self.assertEqual(status["unknownDirectionCount"], 1)
        self.assertEqual(status["freshness"]["latestMessageSentAt"], "2026-01-02")
        missing = self.path.parent / "missing.sqlite3"
        app = FastAPI()
        register_evidence_routes(app, lambda: missing)
        with TestClient(app) as client:
            for route in (
                "status",
                "conversations",
                "conversations/context/messages",
                "conversations/context/packet",
            ):
                result = client.get("/api/v1/evidence/" + route)
                self.assertEqual(result.status_code, 503)
                self.assertEqual(result.json()["detail"]["code"], "evidence_archive_unavailable")
                self.assertNotIn(str(missing), result.text)
                self.assertFalse(missing.exists())
            self.assertEqual(client.post("/api/v1/evidence/status").status_code, 405)
            self.assertEqual(client.get("/api/v1/evidence/arbitrary").status_code, 404)

    def test_gui_route_registration_preserves_existing_routes(self):
        with (
            patch.object(gui_api, "initialize_gui_database"),
            patch.object(gui_api, "DATABASE_PATH", self.path),
        ):
            client = TestClient(gui_api.create_app(allow_test_client=True))
            self.addCleanup(client.close)
            self.assertEqual(client.get("/api/v1/evidence/conversations").status_code, 200)
            self.assertEqual(client.get("/api/v1/conversations").json(), [])
            invalid = client.get("/api/v1/evidence/conversations?startDate=bad")
            self.assertEqual(invalid.status_code, 400)
            self.assertEqual(invalid.json()["detail"]["code"], "evidence_invalid_date")


if __name__ == "__main__":
    unittest.main()
