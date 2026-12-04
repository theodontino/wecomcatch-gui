import base64
import tempfile
import unittest
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from wecomcatch.student_photo_handoff import register_student_photo_handoff_routes


class StudentPhotoHandoffTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.wecom_root = self.root / "WeCom"
        self.images = self.wecom_root / "synthetic-profile" / "Caches" / "Images"
        self.images.mkdir(parents=True)
        self.image_bytes = b"synthetic-image-content"
        (self.images / "student.png").write_bytes(self.image_bytes)
        (self.images / "not-image.txt").write_text("synthetic", encoding="utf-8")
        self.archive = self.root / "archive.sqlite3"
        self.archive.touch()
        self.gui_database = self.root / "gui.sqlite3"
        app = FastAPI()
        register_student_photo_handoff_routes(
            app,
            lambda: self.gui_database,
            lambda: self.archive,
            lambda: self.wecom_root,
        )
        self.client = TestClient(app)

    def tearDown(self):
        self.temp.cleanup()

    def _file_id(self, suffix: str):
        from wecomcatch.local_files import scan_local_wecom_files

        return next(
            item["id"]
            for item in scan_local_wecom_files(self.wecom_root)["files"]
            if item["title"].endswith(suffix)
        )

    def test_teacher_confirmed_image_is_staged_and_available_for_st_pull(self):
        response = self.client.post(
            "/api/v1/student-photo-handoffs",
            json={
                "fileId": self._file_id("student.png"),
                "studentId": "synthetic-student-id",
                "teacherConfirmedSelection": True,
            },
        )
        self.assertEqual(200, response.status_code)
        handoff = response.json()
        self.assertEqual("ready_for_student_track", handoff["state"])
        self.assertNotIn("stagedPath", handoff)

        listing = self.client.get("/api/v1/student-photo-handoffs").json()
        self.assertEqual([handoff["id"]], [item["id"] for item in listing["items"]])
        content = self.client.get(f"/api/v1/student-photo-handoffs/{handoff['id']}/content").json()
        self.assertEqual(self.image_bytes, base64.b64decode(content["imageBase64"]))
        self.assertEqual("synthetic-student-id", content["studentId"])

    def test_selection_requires_teacher_confirmation_and_image_file(self):
        payload = {
            "fileId": self._file_id("student.png"),
            "studentId": "synthetic-student-id",
            "teacherConfirmedSelection": False,
        }
        self.assertEqual(
            400, self.client.post("/api/v1/student-photo-handoffs", json=payload).status_code
        )
        payload.update(
            {"fileId": self._file_id("not-image.txt"), "teacherConfirmedSelection": True}
        )
        self.assertEqual(
            400, self.client.post("/api/v1/student-photo-handoffs", json=payload).status_code
        )


if __name__ == "__main__":
    unittest.main()
