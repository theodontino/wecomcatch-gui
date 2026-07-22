import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from wecomcatch import gui_database


class GuiDatabaseTest(unittest.TestCase):
    def test_mapping_invalidates_when_title_changes_and_batch_is_capped(self):
        with tempfile.TemporaryDirectory() as directory, \
             patch.object(gui_database, "GUI_DATABASE_PATH", Path(directory) / "gui.sqlite3"):
            snapshot = {
                "version": "snapshot-1", "source": "test", "scope": {},
                "classes": [], "semesters": [], "sessions": [],
                "students": [{"id": "student-1", "studentId": "test-S001", "name": "张三", "classId": "class-1"}],
            }
            gui_database.save_directory_snapshot(snapshot)
            gui_database.save_mapping({
                "conversationId": "chat-1", "conversationTitle": "张三家长",
                "studentId": "student-1", "snapshotVersion": "snapshot-1",
            })
            mappings = gui_database.list_mappings({"chat-1": "已改名会话"})
            self.assertEqual("title_changed", mappings[0]["status"])
            gui_database.save_directory_snapshot({
                **snapshot,
                "version": "snapshot-2",
                "students": [],
            })
            mappings = gui_database.list_mappings({"chat-1": "张三家长"})
            self.assertEqual("student_out_of_scope", mappings[0]["status"])
            with self.assertRaisesRegex(ValueError, "50"):
                gui_database.update_candidate_status([str(i) for i in range(51)], "ignored")

    def test_confirmation_requires_mapping_session_summary_and_evidence(self):
        with tempfile.TemporaryDirectory() as directory, \
             patch.object(gui_database, "GUI_DATABASE_PATH", Path(directory) / "gui.sqlite3"):
            candidate = gui_database.create_candidate({
                "conversationId": "chat-1", "conversationTitle": "测试会话",
                "summary": "家长希望多鼓励。",
            })
            with self.assertRaisesRegex(ValueError, "require"):
                gui_database.update_candidate_status([candidate["id"]], "confirmed")

    def test_retention_only_purges_old_terminal_candidates(self):
        with tempfile.TemporaryDirectory() as directory, \
             patch.object(gui_database, "GUI_DATABASE_PATH", Path(directory) / "gui.sqlite3"):
            ignored = gui_database.create_candidate({
                "conversationId": "chat-ignored", "conversationTitle": "已忽略会话",
                "summary": "旧候选", "status": "ignored",
            })
            pending = gui_database.create_candidate({
                "conversationId": "chat-pending", "conversationTitle": "待处理会话",
                "summary": "仍需处理", "status": "pending_review",
            })
            old_timestamp = (datetime.now(timezone.utc) - timedelta(days=31)).isoformat()
            with gui_database.connect_gui() as connection:
                connection.execute(
                    "UPDATE extraction_candidates SET updated_at=? WHERE id IN (?, ?)",
                    (old_timestamp, ignored["id"], pending["id"]),
                )

            self.assertEqual(1, gui_database.purge_terminal_candidates(30))
            self.assertEqual([pending["id"]], [item["id"] for item in gui_database.list_candidates()])

    def test_delete_review_data_preserves_settings(self):
        with tempfile.TemporaryDirectory() as directory, \
             patch.object(gui_database, "GUI_DATABASE_PATH", Path(directory) / "gui.sqlite3"):
            snapshot = {
                "version": "snapshot-delete", "source": "test", "scope": {},
                "classes": [], "semesters": [], "sessions": [],
                "students": [{
                    "id": "student-1", "studentId": "test-S001",
                    "name": "张三", "classId": "class-1",
                }],
            }
            gui_database.save_directory_snapshot(snapshot)
            gui_database.save_mapping({
                "conversationId": "chat-1", "conversationTitle": "张三家长",
                "studentId": "student-1", "snapshotVersion": "snapshot-delete",
            })
            gui_database.create_candidate({
                "conversationId": "chat-1", "conversationTitle": "张三家长",
                "summary": "待删除候选",
            })
            gui_database.save_setting("privacy", {"retentionDays": 90})

            self.assertEqual(
                {"candidates": 1, "mappings": 1, "snapshots": 1},
                gui_database.delete_review_data(),
            )
            self.assertEqual([], gui_database.list_candidates())
            self.assertEqual([], gui_database.list_mappings())
            self.assertEqual([], gui_database.list_directory_snapshots())
            self.assertEqual(
                {"retentionDays": 90}, gui_database.load_settings()["privacy"]
            )


if __name__ == "__main__":
    unittest.main()
