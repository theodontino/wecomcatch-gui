import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from wecomcatch import delivery, gui_database


class StudentTrackLegacyJsonAdapterTest(unittest.TestCase):
    def test_emits_current_candidate_only_contract_and_marks_exported(self):
        with tempfile.TemporaryDirectory() as directory, \
             patch.object(gui_database, "GUI_DATABASE_PATH", Path(directory) / "gui.sqlite3"), \
             patch.object(delivery, "EXPORTS_DIR", Path(directory) / "exports"):
            candidate = gui_database.create_candidate({
                "conversationId": "test-chat", "conversationTitle": "张三家长",
                "studentId": "student-1", "studentBusinessId": "test-S001", "studentName": "张三",
                "sessionCode": "test-session-1", "occurredAt": "2026-01-02T10:00:00Z",
                "summary": "家长希望在课堂上多给予鼓励。", "confidence": "high",
                "evidence": [{"messageId": "test-message-1", "quote": "希望多鼓励"}],
            })
            gui_database.update_candidate_status([candidate["id"]], "confirmed")
            adapter = delivery.StudentTrackLegacyJsonAdapter()
            preview = adapter.preview([candidate["id"]])

            self.assertTrue(preview["valid"])
            self.assertEqual("wecomcatch", preview["payload"]["source"])
            self.assertEqual("candidateOnly", preview["payload"]["mode"])
            record = preview["payload"]["records"][0]
            self.assertEqual(["test-message-1"], record["source"]["messageIds"])
            self.assertEqual("test-session-1", record["sessionCode"])
            self.assertEqual("test-S001", record["matchedStudent"]["studentId"])

            result = adapter.export([candidate["id"]])
            self.assertTrue(Path(result["path"]).is_file())
            self.assertEqual("exported", gui_database.get_candidate(candidate["id"])["status"])

    def test_rejects_duplicate_source_messages_in_one_batch(self):
        with tempfile.TemporaryDirectory() as directory, \
             patch.object(gui_database, "GUI_DATABASE_PATH", Path(directory) / "gui.sqlite3"):
            ids = []
            for index in range(2):
                candidate = gui_database.create_candidate({
                    "conversationId": f"test-chat-{index}", "conversationTitle": "测试会话",
                    "studentId": f"student-{index}", "studentBusinessId": f"test-S00{index}", "studentName": "张三",
                    "sessionCode": "test-session-1", "summary": f"测试摘要 {index}",
                    "evidence": [{"messageId": "shared-message", "quote": "同一证据"}],
                })
                gui_database.update_candidate_status([candidate["id"]], "confirmed")
                ids.append(candidate["id"])
            preview = delivery.StudentTrackLegacyJsonAdapter().preview(ids)
            self.assertFalse(preview["valid"])
            self.assertIn("duplicate_message", [item["code"] for item in preview["errors"]])


if __name__ == "__main__":
    unittest.main()
