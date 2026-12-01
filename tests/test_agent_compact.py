"""Synthetic tests for wcg-agent --compact and multi-conversation queries."""

import io
import json
import sqlite3
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit

from fastapi import FastAPI
from fastapi.testclient import TestClient

from wecomcatch import __version__
from wecomcatch.agent_client import AgentClient, main
from wecomcatch.database import SCHEMA
from wecomcatch.evidence_browser import register_evidence_routes


class AgentCompactTest(unittest.TestCase):
    def _identity(self):
        return {
            "service": "wecomcatch-gui",
            "apiVersion": "v1",
            "appVersion": __version__,
            "pid": 1,
        }

    def test_compact_single_and_multi_conversation_messages_with_filters_and_tail(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "synthetic.sqlite3"
            with sqlite3.connect(path) as db:
                db.executescript(SCHEMA)
                for cid, title, seen in (
                    ("conv-a", "Synthetic Parent A", "2026-01-03T10:00:00+08:00"),
                    ("conv-b", "Synthetic Parent B", "2026-01-03T09:00:00+08:00"),
                ):
                    db.execute(
                        "INSERT INTO conversation_registry VALUES (?,'synthetic',?,0)", (cid, seen)
                    )
                    db.execute(
                        "INSERT INTO conversation_observations (scan_id,registry_id,observed_title,observed_at) "
                        "VALUES ('synthetic',?,?,?)",
                        (cid, title, seen),
                    )
                rows = [
                    (
                        "sha256:" + "a" * 64,
                        "conv-a",
                        "2026-01-01T09:00:00+08:00",
                        "2026-01-01 09:00",
                        "incoming",
                        0,
                        "Old note",
                    ),
                    (
                        "sha256:" + "b" * 64,
                        "conv-a",
                        "2026-01-03T08:00:00+08:00",
                        "2026-01-03 08:00",
                        "incoming",
                        1,
                        "Midterm paper note",
                    ),
                    ("sha256:" + "c" * 64, "conv-a", None, None, "unknown", 2, "Follow-up line"),
                    (
                        "sha256:" + "d" * 64,
                        "conv-b",
                        "2026-01-03T08:30:00+08:00",
                        "2026-01-03 08:30",
                        "outgoing",
                        0,
                        "Please send sheet",
                    ),
                    (
                        "sha256:" + "e" * 64,
                        "conv-b",
                        "2026-01-03T09:00:00+08:00",
                        "2026-01-03 09:00",
                        "incoming",
                        1,
                        "Will send tonight",
                    ),
                ]
                for mid, cid, sent, tctx, direction, seq, body in rows:
                    db.execute(
                        "INSERT INTO messages (id,conversation_id,content,sent_at,time_context,direction,sequence_order,message_type,created_at) "
                        "VALUES (?,?,?,?,?,?,?,'text','2026-01-03')",
                        (mid, cid, body, sent, tctx, direction, seq),
                    )
            app = FastAPI()
            app.get("/api/v1/runtime/identity")(self._identity)
            register_evidence_routes(app, lambda: path)
            with TestClient(app) as api:

                def api_get(request, timeout):
                    parsed = urlsplit(request.full_url)
                    response = api.get(parsed.path + ("?" + parsed.query if parsed.query else ""))
                    return io.BytesIO(response.content)

                client = AgentClient(3211)
                with (
                    patch.object(client.opener, "open", side_effect=api_get),
                    patch("wecomcatch.agent_client.AgentClient", return_value=client),
                ):
                    out_search = io.StringIO()
                    with redirect_stdout(out_search):
                        self.assertEqual(main(["search", "--query", "Synthetic", "--compact"]), 0)
                    self.assertIn("conv-a | Synthetic Parent A", out_search.getvalue())
                    self.assertNotIn("sha256:", out_search.getvalue())

                    out_multi = io.StringIO()
                    with redirect_stdout(out_multi):
                        self.assertEqual(
                            main(
                                [
                                    "messages",
                                    "conv-a",
                                    "conv-b",
                                    "--start-date",
                                    "2026-01-03",
                                    "--tail",
                                    "1",
                                    "--compact",
                                ]
                            ),
                            0,
                        )
                    text = out_multi.getvalue()
                    self.assertIn("=== Synthetic Parent A (conv-a) total=1 ===", text)
                    self.assertIn("Midterm paper note", text)
                    self.assertNotIn("Old note", text)
                    self.assertIn("=== Synthetic Parent B (conv-b) total=2 ===", text)
                    self.assertIn("Will send tonight", text)
                    self.assertNotIn("Please send sheet", text)
                    self.assertNotIn("sha256:", text)

                    out_err = io.StringIO()
                    with redirect_stdout(out_err):
                        self.assertEqual(main(["confirm", "synthetic-id", "--compact"]), 2)
                    self.assertEqual(
                        json.loads(out_err.getvalue())["error"]["code"],
                        "agent_invalid_arguments",
                    )

    def test_conversation_files_and_doctor_compact_formatting(self):
        from wecomcatch.agent_compact import format_compact

        conv_files = {
            "conversation": {"id": "conv-a", "title": "Synthetic A"},
            "total": 1,
            "items": [
                {
                    "message": {
                        "sentAt": "2026-01-03T10:00:00+08:00",
                        "timeContext": "2026-01-03 10:00",
                        "content": "See attached DemoReport.pdf",
                    },
                    "matchStatus": "matched",
                    "mentionedFilenames": ["DemoReport.pdf"],
                    "localFiles": [{"title": "DemoReport.pdf"}],
                }
            ],
        }
        rendered_cf = format_compact("conversation-files", conv_files)
        self.assertIn(
            "[2026-01-03 10:00] matched files=DemoReport.pdf | See attached DemoReport.pdf",
            rendered_cf,
        )

        rendered_doc = format_compact(
            "doctor",
            {
                "overallStatus": "attention",
                "observedAt": "2026-01-03T10:00:00Z",
                "checks": [
                    {
                        "id": "accessibility",
                        "title": "macOS 辅助功能",
                        "status": "warning",
                        "error": {"code": "accessibility_unavailable", "cause": "需要授权"},
                    }
                ],
            },
        )
        self.assertIn("overall=attention", rendered_doc)
        self.assertIn("accessibility_unavailable: 需要授权", rendered_doc)


if __name__ == "__main__":
    unittest.main()
