"""End-to-end GUI API flow with temporary databases and loopback fake services."""

import hashlib
import json
import sqlite3
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from wecomcatch import database, gui_api, gui_database, handoff, message_packages, triage
from wecomcatch.gui_api import ALLOWED_ORIGIN, create_app


class _FakeIntegrationHandler(BaseHTTPRequestHandler):
    roster = {}
    fail_marker = "SYNTHETIC_FAIL_CASE"
    failure_enabled = True
    directory_calls = 0
    model_calls = 0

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
        type(self).model_calls += 1
        length = int(self.headers.get("Content-Length") or 0)
        request = json.loads(self.rfile.read(length).decode("utf-8"))
        user_payload = json.loads(request["messages"][1]["content"])
        contents = [str(item.get("content") or "") for item in user_payload["messages"]]
        if type(self).failure_enabled and any(
            type(self).fail_marker in content for content in contents
        ):
            self._json(500, {"error": "synthetic_model_failure"})
            return
        student_name = user_payload["rosterCandidates"][0]["name"]
        result = {
            "decision": "student_related",
            "studentNames": [student_name],
            "relevantMessageIds": ["M001"],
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
        _FakeIntegrationHandler.failure_enabled = True
        _FakeIntegrationHandler.directory_calls = 0
        _FakeIntegrationHandler.model_calls = 0
        _FakeIntegrationHandler.roster = {
            "version": "synthetic-directory-v1",
            "source": "synthetic-st",
            "scope": {},
            "classes": [{"id": "class-1", "name": "虚构班级"}],
            "semesters": [],
            "sessions": [],
            "students": [
                {"id": "student-1", "studentId": "S001", "name": "虚构学生甲", "classId": "class-1"},
                {"id": "student-2", "studentId": "S002", "name": "虚构学生乙", "classId": "class-1"},
            ],
        }
        self.patchers = [
            patch.object(database, "DATABASE_PATH", self.archive_path),
            patch.object(message_packages, "DATABASE_PATH", self.archive_path),
            patch.object(gui_api, "DATABASE_PATH", self.archive_path),
            patch.object(gui_api, "GUI_DATABASE_PATH", self.gui_path),
            patch.object(gui_database, "GUI_DATABASE_PATH", self.gui_path),
            patch.object(handoff, "STUDENT_TRACK_EXCHANGE_ROOT", self.exchange_root),
            patch.object(gui_api, "ModelKeychain", _FakeKeychain),
            patch.object(triage, "ModelKeychain", _FakeKeychain),
        ]
        for patcher in self.patchers:
            patcher.start()
        self._seed_archive()
        gui_database.initialize_gui_database()
        gui_database.save_setting(
            "studentTrack", {"enabled": True, "baseUrl": self.base_url}
        )
        gui_database.save_setting("rosterPolicy", {"enabled": True, "bindingMode": "suggest"})
        gui_database.save_setting(
            "modelProfiles",
            [{
                "id": "synthetic-triage",
                "name": "Synthetic Triage",
                "baseUrl": self.base_url + "/v1",
                "model": "synthetic-model",
                "location": "local",
                "enabled": True,
                "timeoutSeconds": 5,
                "reasoningEffort": "none",
            }],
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
        database.record_scan([
            {
                "id": conversation_id,
                "title": title,
                "subtitle": subtitle,
                "identity_hint": conversation_id,
                "row_index": index,
                "archive_filter": {"excluded": False},
            }
            for index, (conversation_id, title, subtitle) in enumerate(conversations, start=1)
        ], "synthetic-scan")
        for index, (conversation_id, title, _subtitle) in enumerate(conversations, start=1):
            marker = "" if index == 1 else " SYNTHETIC_FAIL_CASE"
            database.merge_messages([{
                "id": f"message-{index}",
                "conversation_id": conversation_id,
                "sent_at": f"2026-08-01T{index + 8:02d}:00:00+08:00",
                "time_context": "2026-08-01",
                "sender": title,
                "direction": "incoming",
                "message_type": "text",
                "content": f"虚构学生学习进展证据{marker}",
                "source_snapshot": "synthetic.json",
                "source_row": 1,
                "confidence": 1.0,
                "extracted_at": "2026-08-01T00:00:00+00:00",
            }])
        with sqlite3.connect(self.archive_path) as connection:
            connection.execute(
                "UPDATE conversation_archive_log SET archive_status='complete', "
                "last_archived_at='2026-08-01T02:00:00+00:00'"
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


if __name__ == "__main__":
    unittest.main()
