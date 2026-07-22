import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from wecomcatch import database, gui_api, gui_database, message_packages
from wecomcatch.gui_api import ALLOWED_ORIGIN, create_app


class GuiApiSecurityTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path_patch = patch.object(
            gui_database, "GUI_DATABASE_PATH", Path(self.temp.name) / "gui.sqlite3"
        )
        self.path_patch.start()
        self.client = TestClient(
            create_app(static_directory=Path(self.temp.name) / "missing", allow_test_client=True)
        )

    def tearDown(self):
        self.client.close()
        self.path_patch.stop()
        self.temp.cleanup()

    def test_mutation_requires_exact_origin_and_csrf_cookie_header_pair(self):
        response = self.client.post("/api/v1/tasks/unsupported")
        self.assertEqual(403, response.status_code)

        token_response = self.client.get("/api/v1/security/csrf")
        token = token_response.json()["token"]
        response = self.client.post(
            "/api/v1/tasks/unsupported",
            headers={"Origin": "http://localhost:3210", "X-CSRF-Token": token},
        )
        self.assertEqual(403, response.status_code)

        response = self.client.post(
            "/api/v1/tasks/unsupported",
            headers={"Origin": ALLOWED_ORIGIN, "X-CSRF-Token": token},
        )
        self.assertEqual(409, response.status_code)

    def test_rejects_forwarded_requests_and_unexpected_host(self):
        for header, value in (
            ("Forwarded", "for=127.0.0.1"),
            ("X-Forwarded-For", "127.0.0.1"),
            ("X-Forwarded-Host", "127.0.0.1:3210"),
            ("X-Forwarded-Proto", "http"),
            ("X-Real-IP", "127.0.0.1"),
        ):
            with self.subTest(header=header):
                response = self.client.get(
                    "/api/v1/security/csrf", headers={header: value}
                )
                self.assertEqual(403, response.status_code)

        response = self.client.get(
            "/api/v1/security/csrf", headers={"Host": "untrusted.example"}
        )
        self.assertEqual(403, response.status_code)

    def test_review_data_deletion_requires_exact_confirmation(self):
        gui_database.create_candidate({
            "conversationId": "chat-1", "conversationTitle": "测试会话",
            "summary": "待删除候选",
        })
        token = self.client.get("/api/v1/security/csrf").json()["token"]
        headers = {"Origin": ALLOWED_ORIGIN, "X-CSRF-Token": token}

        response = self.client.request(
            "DELETE", "/api/v1/privacy/data",
            headers=headers, json={"confirmation": "delete"},
        )
        self.assertEqual(400, response.status_code)
        self.assertEqual(1, len(gui_database.list_candidates()))

        response = self.client.request(
            "DELETE", "/api/v1/privacy/data",
            headers=headers, json={"confirmation": "DELETE"},
        )
        self.assertEqual(200, response.status_code)
        self.assertEqual(1, response.json()["deleted"]["candidates"])
        self.assertEqual([], gui_database.list_candidates())


class MessagePackageApiTest(unittest.TestCase):
    def test_returns_generic_versioned_packages_without_student_fields(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            archive_path = root / "archive.sqlite3"
            with patch.object(database, "DATABASE_PATH", archive_path), \
                 patch.object(message_packages, "DATABASE_PATH", archive_path), \
                 patch.object(gui_api, "DATABASE_PATH", archive_path), \
                 patch.object(gui_database, "GUI_DATABASE_PATH", root / "gui.sqlite3"):
                database.initialize()
                database.record_scan([{
                    "id": "chat-1", "title": "Example", "subtitle": "preview",
                    "identity_hint": "example", "row_index": 1,
                    "archive_filter": {"excluded": False},
                }], "scan-1")
                database.merge_messages([{
                    "id": "message-1", "conversation_id": "chat-1",
                    "sent_at": "2026-07-22T10:00:00+08:00",
                    "time_context": "2026-07-22 10:00", "sender": "sender",
                    "direction": "incoming", "message_type": "text",
                    "content": "请确认这件事情，可以吗？", "source_snapshot": "snapshot.json",
                    "source_row": 1, "confidence": 0.9,
                    "extracted_at": "2026-07-22T02:00:00+00:00",
                }])
                with TestClient(
                    create_app(static_directory=root / "missing", allow_test_client=True)
                ) as client:
                    response = client.get("/api/v1/message-packages?limit=10")

                self.assertEqual(200, response.status_code)
                payload = response.json()
                self.assertEqual("wcc.candidate-message-package.v1", payload["contractVersion"])
                self.assertEqual(1, len(payload["packages"]))
                self.assertNotIn("studentId", payload["packages"][0])


if __name__ == "__main__":
    unittest.main()
