"""End-to-end GUI API flow with temporary databases and loopback fake services."""

import hashlib
import json
import sqlite3
import tempfile
import threading
import unittest
from contextlib import closing
from datetime import date, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from wecomcatch import database, gui_api, gui_database, handoff, message_packages, triage
from wecomcatch.gui_api import ALLOWED_ORIGIN, create_app


class _FakeIntegrationHandler(BaseHTTPRequestHandler):
    roster = {}
    fail_marker = "SYNTHETIC_FAIL_CASE"
    invalid_reference_marker = "SYNTHETIC_INVALID_REFERENCE"
    failure_enabled = True
    directory_calls = 0
    model_calls = 0
    model_requests = []
    state_lock = threading.Lock()

    def do_GET(self):
        if self.path.startswith("/api/integrations/wecomcatch/v1/directory"):
            type(self).directory_calls += 1
            self._json(200, type(self).roster)
            return
        self._json(404, {"error": "not_found"})

    def do_POST(self):
        if self.path != "/v1/chat/completions":
            self._json(404, {"error": "not_found"})
            return
        length = int(self.headers.get("Content-Length") or 0)
        request = json.loads(self.rfile.read(length).decode("utf-8"))
        user_payload = json.loads(request["messages"][1]["content"])
        contents = [str(item.get("content") or "") for item in user_payload["messages"]]
        with type(self).state_lock:
            type(self).model_calls += 1
            type(self).model_requests.append(contents)
        if type(self).failure_enabled and any(
            type(self).fail_marker in content for content in contents
        ):
            self._json(500, {"error": "synthetic_model_failure"})
            return
        student_name = user_payload["rosterCandidates"][0]["name"]
        relevant_ids = (
            ["M999"]
            if any(type(self).invalid_reference_marker in content for content in contents)
            else ["M001"]
        )
        result = {
            "decision": "student_related",
            "studentNames": [student_name],
            "relevantMessageIds": relevant_ids,
            "reasonCodes": [
                "feedback_category_learning_progress",
                "feedback_priority_high",
            ],
        }
        self._json(
            200,
            {"choices": [{"message": {"content": json.dumps(result)}}]},
        )

    def log_message(self, format, *args):
        return

    def _json(self, status, payload):
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class _FakeKeychain:
    values = {"student-track-integration": "synthetic-token"}

    def __init__(self, account="default"):
        self.account = account

    def exists(self):
        return self.account in self.values

    def load(self):
        return self.values.get(self.account, "")

    def save(self, value):
        self.values[self.account] = value

    def delete(self):
        self.values.pop(self.account, None)


class GuiMainFlowIntegrationTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="wcc-e2e-")
        self.root = Path(self.temp.name)
        self.archive_path = self.root / "archive.sqlite3"
        self.gui_path = self.root / "gui.sqlite3"
        self.exchange_root = self.root / "exchange"
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), _FakeIntegrationHandler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base_url = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.source = {
            "id": "source-a",
            "label": "合成来源 A",
            "type": "wecom-accessibility",
            "accountLabel": "synthetic",
        }
        _FakeIntegrationHandler.failure_enabled = True
        _FakeIntegrationHandler.directory_calls = 0
        _FakeIntegrationHandler.model_calls = 0
        _FakeIntegrationHandler.model_requests = []
        _FakeIntegrationHandler.roster = {
            "version": "synthetic-directory-v1",
            "source": "synthetic-st",
            "scope": {},
            "classes": [{"id": "class-1", "name": "虚构班级"}],
            "semesters": [],
            "sessions": [],
            "students": [
                {
                    "id": "student-1",
                    "studentId": "S001",
                    "name": "虚构学生甲",
                    "classId": "class-1",
                },
                {
                    "id": "student-2",
                    "studentId": "S002",
                    "name": "虚构学生乙",
                    "classId": "class-1",
                },
            ],
        }
        self.patchers = [
            patch.object(database, "DATABASE_PATH", self.archive_path),
            patch.object(message_packages, "DATABASE_PATH", self.archive_path),
            patch.object(gui_api, "DATABASE_PATH", self.archive_path),
            patch.object(gui_api, "GUI_DATABASE_PATH", self.gui_path),
            patch.object(gui_database, "GUI_DATABASE_PATH", self.gui_path),
            patch.object(handoff, "STUDENT_TRACK_EXCHANGE_ROOT", self.exchange_root),
            patch.object(gui_api, "PIPELINE_OPERATION_LOCK", threading.Lock()),
            patch.object(gui_api, "source_profile", side_effect=lambda: dict(self.source)),
            patch.object(message_packages, "source_profile", side_effect=lambda: dict(self.source)),
            patch.object(gui_api, "ModelKeychain", _FakeKeychain),
            patch.object(triage, "ModelKeychain", _FakeKeychain),
        ]
        for patcher in self.patchers:
            patcher.start()
        self._seed_archive()
        gui_database.initialize_gui_database()
        gui_database.save_setting("studentTrack", {"enabled": True, "baseUrl": self.base_url})
        gui_database.save_setting("rosterPolicy", {"enabled": True, "bindingMode": "suggest"})
        gui_database.save_setting(
            "modelProfiles",
            [
                {
                    "id": "synthetic-triage",
                    "name": "Synthetic Triage",
                    "baseUrl": self.base_url + "/v1",
                    "model": "synthetic-model",
                    "location": "local",
                    "enabled": True,
                    "timeoutSeconds": 5,
                    "reasoningEffort": "none",
                }
            ],
        )
        gui_database.save_setting(
            "modelAssignments", {"triageProfileId": "synthetic-triage", "summaryProfileId": None}
        )
        self.client = TestClient(
            create_app(static_directory=self.root / "missing", allow_test_client=True)
        )
        token = self.client.get("/api/v1/security/csrf").json()["token"]
        self.headers = {"Origin": ALLOWED_ORIGIN, "X-CSRF-Token": token}

    def tearDown(self):
        self.client.close()
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        for patcher in reversed(self.patchers):
            patcher.stop()
        gui_database._INITIALIZED_DATABASES.discard(str(self.gui_path.resolve()))
        self.temp.cleanup()

    def _seed_archive(self):
        database.initialize()
        conversations = [
            ("conversation-a", "虚构学生甲家长", "正常合成场景"),
            ("conversation-b", "虚构学生乙家长", "失败恢复场景"),
        ]
        database.record_scan(
            [
                {
                    "id": conversation_id,
                    "title": title,
                    "subtitle": subtitle,
                    "identity_hint": conversation_id,
                    "row_index": index,
                    "archive_filter": {"excluded": False},
                }
                for index, (conversation_id, title, subtitle) in enumerate(conversations, start=1)
            ],
            "synthetic-scan",
        )
        day = (date.today() - timedelta(days=1)).isoformat()
        for index, (conversation_id, title, _subtitle) in enumerate(conversations, start=1):
            marker = "" if index == 1 else " SYNTHETIC_FAIL_CASE"
            database.merge_messages(
                [
                    {
                        "id": f"message-{index}",
                        "conversation_id": conversation_id,
                        "sent_at": f"{day}T{index + 8:02d}:00:00+08:00",
                        "time_context": day,
                        "sender": title,
                        "direction": "incoming",
                        "message_type": "text",
                        "content": f"虚构学生学习进展证据{marker}",
                        "source_snapshot": "synthetic.json",
                        "source_row": 1,
                        "confidence": 1.0,
                        "extracted_at": f"{day}T00:00:00+00:00",
                    }
                ]
            )
        with closing(sqlite3.connect(self.archive_path)) as connection:
            with connection:
                connection.execute(
                    "UPDATE conversation_archive_log SET archive_status='complete', "
                    "last_archived_at=?",
                    (f"{day}T02:00:00+00:00",),
                )

    def _save_ready_segment(
        self,
        conversation_id="conversation-a",
        message_id="message-1",
        source_id="",
    ):
        package = message_packages.load_archived_message_package(
            [message_id],
            conversation_id,
            source_id=source_id or self.source["id"],
        )
        snapshot = dict(_FakeIntegrationHandler.roster)
        gui_database.save_directory_snapshot(snapshot)
        student = snapshot["students"][0 if conversation_id == "conversation-a" else 1]
        return gui_database.save_triage_segment(
            package,
            {
                "decision": "student_related",
                "studentNames": [student["name"]],
                "unmatchedStudentNames": [],
                "relevantMessageIds": [message_id],
                "reasonCodes": [
                    "feedback_category_learning_progress",
                    "feedback_priority_high",
                ],
                "classifier": "synthetic-triage",
            },
            snapshot,
        )

    def test_roster_gate_model_failure_retry_and_handoff_publish(self):
        refreshed = self.client.post("/api/v1/directory/refresh", headers=self.headers)
        self.assertEqual(200, refreshed.status_code)
        self.assertEqual(2, refreshed.json()["studentCount"])

        gated = self.client.post("/api/v1/roster-gate/run", headers=self.headers)
        self.assertEqual(200, gated.status_code)
        self.assertEqual(2, gated.json()["pendingTriage"])

        triaged = self.client.post(
            "/api/v1/triage/run",
            headers=self.headers,
            json={"limit": 100, "packageIds": []},
        )
        self.assertEqual(409, triaged.status_code)
        self.assertEqual("model_service_unavailable", triaged.json()["detail"]["code"])

        # A provider failure stops the batch. The durable prefix remains ready,
        # while the failed item stays pending instead of becoming fake business
        # uncertainty or being skipped by the global watermark.
        ready = self.client.get("/api/v1/triage", params={"status": "ready_delivery"}).json()
        pending = self.client.get("/api/v1/triage", params={"status": "pending_triage"}).json()
        self.assertEqual(["conversation-a"], [item["conversationId"] for item in ready])
        self.assertEqual(["conversation-b"], [item["conversationId"] for item in pending])

        success_segment = ready[0]
        published = self.client.post(
            f"/api/v1/handoff/publish/{success_segment['id']}", headers=self.headers
        )
        self.assertEqual(200, published.status_code)

        _FakeIntegrationHandler.failure_enabled = False
        resumed = self.client.post(
            "/api/v1/triage/run",
            headers=self.headers,
            json={"limit": 100, "packageIds": []},
        )
        self.assertEqual(200, resumed.status_code)
        self.assertEqual(1, resumed.json()["processed"])
        failed_segment = resumed.json()["segments"][0]
        self.assertEqual("conversation-b", failed_segment["conversationId"])
        self.assertEqual("ready_delivery", failed_segment["status"])
        republished = self.client.post(
            f"/api/v1/handoff/publish/{failed_segment['id']}", headers=self.headers
        )
        self.assertEqual(200, republished.status_code)

        packages = sorted(self.exchange_root.rglob("*.json"))
        markers = sorted(self.exchange_root.rglob("*.sha256"))
        self.assertEqual(2, len(packages))
        self.assertEqual(2, len(markers))
        for package_path in packages:
            marker_path = package_path.with_suffix(".sha256")
            self.assertEqual(
                hashlib.sha256(package_path.read_bytes()).hexdigest(),
                marker_path.read_text(encoding="utf-8").strip(),
            )
            payload = json.loads(package_path.read_text(encoding="utf-8"))
            self.assertNotIn("studentId", json.dumps(payload))
        self.assertEqual(1, _FakeIntegrationHandler.directory_calls)
        self.assertEqual(3, _FakeIntegrationHandler.model_calls)

    def test_publish_and_defer_share_one_nonblocking_pipeline_lease(self):
        ready = self._save_ready_segment()
        entered_loader = threading.Event()
        release_loader = threading.Event()
        real_loader = handoff.load_archived_message_package
        publish_result = {}

        def blocked_loader(*args, **kwargs):
            package = real_loader(*args, **kwargs)
            entered_loader.set()
            self.assertTrue(release_loader.wait(timeout=2))
            return package

        def publish():
            publish_result["response"] = self.client.post(
                f"/api/v1/handoff/publish/{ready['id']}", headers=self.headers
            )

        with patch.object(handoff, "load_archived_message_package", side_effect=blocked_loader):
            worker = threading.Thread(target=publish)
            worker.start()
            self.assertTrue(entered_loader.wait(timeout=2))
            deferred = self.client.post(
                f"/api/v1/exceptions/{ready['id']}/defer", headers=self.headers
            )
            release_loader.set()
            worker.join(timeout=2)

        self.assertFalse(worker.is_alive())
        self.assertEqual(409, deferred.status_code)
        self.assertEqual("pipeline_busy", deferred.json()["detail"]["code"])
        self.assertEqual(200, publish_result["response"].status_code)
        saved = gui_database.get_triage_segment(ready["id"])
        self.assertEqual("handoff_published", saved["status"])
        self.assertIsNone(saved["deferredAt"])
        self.assertEqual(1, len(list(self.exchange_root.rglob("*.sha256"))))

    def test_invalid_model_item_is_isolated_and_later_item_progresses(self):
        with sqlite3.connect(self.archive_path) as connection:
            connection.execute(
                "UPDATE messages SET content=? WHERE id='message-1'",
                ("虚构学习证据 SYNTHETIC_INVALID_REFERENCE",),
            )
            connection.execute(
                "UPDATE messages SET content=? WHERE id='message-2'",
                ("虚构学生乙学习进展证据",),
            )
        _FakeIntegrationHandler.failure_enabled = False
        self.assertEqual(
            200, self.client.post("/api/v1/directory/refresh", headers=self.headers).status_code
        )
        self.assertEqual(
            200, self.client.post("/api/v1/roster-gate/run", headers=self.headers).status_code
        )

        triaged = self.client.post(
            "/api/v1/triage/run",
            headers=self.headers,
            json={"limit": 100, "packageIds": []},
        )

        self.assertEqual(200, triaged.status_code)
        self.assertEqual(2, triaged.json()["processed"])
        by_conversation = {item["conversationId"]: item for item in triaged.json()["segments"]}
        self.assertEqual("needs_triage", by_conversation["conversation-a"]["status"])
        self.assertIn(
            "model_failed:invalid_message_reference",
            by_conversation["conversation-a"]["reasonCodes"],
        )
        self.assertEqual("ready_delivery", by_conversation["conversation-b"]["status"])
        calls_after_first_run = _FakeIntegrationHandler.model_calls
        repeated = self.client.post(
            "/api/v1/triage/run",
            headers=self.headers,
            json={"limit": 100, "packageIds": []},
        )
        self.assertEqual(200, repeated.status_code)
        self.assertEqual(0, repeated.json()["processed"])
        self.assertEqual(calls_after_first_run, _FakeIntegrationHandler.model_calls)

    def test_empty_roster_refresh_and_gate_preserve_live_queue_and_watermarks(self):
        self.assertEqual(
            200, self.client.post("/api/v1/directory/refresh", headers=self.headers).status_code
        )
        self.assertEqual(
            200, self.client.post("/api/v1/roster-gate/run", headers=self.headers).status_code
        )
        pending = self.client.get("/api/v1/triage", params={"status": "pending_triage"}).json()
        deferred = self.client.post(
            f"/api/v1/exceptions/{pending[0]['id']}/defer", headers=self.headers
        )
        self.assertEqual(200, deferred.status_code)
        before = {item["id"]: gui_database.get_triage_segment(item["id"]) for item in pending}
        before_gate_watermark = gui_database.get_roster_gate_watermark(self.source["id"])
        before_triage_watermark = gui_database.get_triage_watermark(self.source["id"])

        empty = {
            **_FakeIntegrationHandler.roster,
            "version": "synthetic-directory-empty",
            "students": [],
        }
        _FakeIntegrationHandler.roster = empty
        refreshed = self.client.post("/api/v1/directory/refresh", headers=self.headers)
        self.assertEqual(409, refreshed.status_code)
        self.assertEqual("student_track_directory_empty", refreshed.json()["detail"]["code"])
        self.assertEqual(
            "synthetic-directory-v1", gui_database.list_directory_snapshots()[0]["version"]
        )

        gui_database.save_directory_snapshot(empty)
        gated = self.client.post("/api/v1/roster-gate/run", headers=self.headers)
        self.assertEqual(409, gated.status_code)
        self.assertEqual("roster_snapshot_empty", gated.json()["detail"]["code"])
        for segment_id, previous in before.items():
            current = gui_database.get_triage_segment(segment_id)
            self.assertEqual(previous["status"], current["status"])
            self.assertEqual(previous["deferredAt"], current["deferredAt"])
            self.assertEqual(previous["trashedAt"], current["trashedAt"])
        self.assertEqual(
            before_gate_watermark,
            gui_database.get_roster_gate_watermark(self.source["id"]),
        )
        self.assertEqual(
            before_triage_watermark,
            gui_database.get_triage_watermark(self.source["id"]),
        )

    def test_filtered_conversation_never_reaches_model_or_handoff(self):
        with sqlite3.connect(self.archive_path) as connection:
            connection.execute(
                "UPDATE conversation_registry SET is_filtered=1 WHERE registry_id='conversation-b'"
            )
        filtered_detail = self.client.get("/api/v1/conversations/conversation-b/messages")
        self.assertEqual(404, filtered_detail.status_code)
        self.assertNotIn("SYNTHETIC_FAIL_CASE", filtered_detail.text)
        _FakeIntegrationHandler.failure_enabled = False
        self.assertEqual(
            200, self.client.post("/api/v1/directory/refresh", headers=self.headers).status_code
        )
        gated = self.client.post("/api/v1/roster-gate/run", headers=self.headers)
        self.assertEqual(200, gated.status_code)
        self.assertEqual(1, gated.json()["pendingTriage"])
        triaged = self.client.post(
            "/api/v1/triage/run",
            headers=self.headers,
            json={"limit": 100, "packageIds": []},
        )
        self.assertEqual(200, triaged.status_code)
        self.assertEqual(
            ["conversation-a"], [item["conversationId"] for item in triaged.json()["segments"]]
        )
        flattened_requests = json.dumps(_FakeIntegrationHandler.model_requests, ensure_ascii=False)
        self.assertNotIn("SYNTHETIC_FAIL_CASE", flattened_requests)

        ready = triaged.json()["segments"][0]
        with sqlite3.connect(self.archive_path) as connection:
            connection.execute(
                "UPDATE conversation_registry SET is_filtered=1 WHERE registry_id='conversation-a'"
            )
        overview = self.client.get("/api/v1/handoff")
        self.assertEqual(200, overview.status_code)
        self.assertEqual(0, overview.json()["readyCount"])
        self.assertNotIn(
            ready["id"],
            [item["id"] for item in overview.json()["readyItems"]],
        )
        incomplete = self.client.get("/api/v1/triage/incomplete")
        self.assertEqual(200, incomplete.status_code)
        self.assertEqual(0, incomplete.json()["readyDelivery"])
        published = self.client.post(f"/api/v1/handoff/publish/{ready['id']}", headers=self.headers)
        self.assertEqual(409, published.status_code)
        self.assertEqual("conversation_filtered", published.json()["detail"]["code"])
        self.assertEqual([], list(self.exchange_root.rglob("*.sha256")))
        self.assertEqual([], self.client.get("/api/v1/triage").json())

    def test_current_source_scopes_lists_mutations_and_historical_publish(self):
        foreign = self._save_ready_segment(source_id="source-b")
        self.assertEqual([], self.client.get("/api/v1/triage").json())
        hidden_publish = self.client.post(
            f"/api/v1/handoff/publish/{foreign['id']}", headers=self.headers
        )
        self.assertEqual(404, hidden_publish.status_code)
        hidden_defer = self.client.post(
            f"/api/v1/exceptions/{foreign['id']}/defer", headers=self.headers
        )
        self.assertEqual(404, hidden_defer.status_code)

        self.source["id"] = "source-b"
        visible = self.client.get("/api/v1/triage").json()
        self.assertEqual([foreign["id"]], [item["id"] for item in visible])
        published = self.client.post(
            f"/api/v1/handoff/publish/{foreign['id']}", headers=self.headers
        )
        self.assertEqual(200, published.status_code)
        package_paths = list((self.exchange_root / "v1" / "packages" / "source-b").glob("*.json"))
        self.assertEqual(1, len(package_paths))
        payload = json.loads(package_paths[0].read_text(encoding="utf-8"))
        self.assertEqual("source-b", payload["source"]["id"])


if __name__ == "__main__":
    unittest.main()
