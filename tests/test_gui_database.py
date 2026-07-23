import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from wecomcatch import gui_database


class GuiDatabaseTest(unittest.TestCase):
    def test_unmatched_past_student_can_be_archived_as_a_retired_identity(self):
        with tempfile.TemporaryDirectory() as directory, \
             patch.object(gui_database, "GUI_DATABASE_PATH", Path(directory) / "gui.sqlite3"):
            snapshot = {
                "version": "snapshot-retired", "source": "test", "scope": {},
                "classes": [], "semesters": [], "sessions": [], "students": [],
            }
            package = {
                "id": "pkg-retired-1", "sourceId": "source-1", "sourceWatermark": 1,
                "conversation": {"id": "chat-1", "title": "教师工作台"},
                "timeRange": {
                    "start": "2025-01-01T09:00:00+08:00",
                    "end": "2025-01-01T09:01:00+08:00",
                },
                "messages": [{"id": "message-1"}],
                "fingerprint": "sha256:retired-1",
            }
            result = {
                "decision": "student_related", "studentNames": [],
                "unmatchedStudentNames": ["旧学生"],
                "relevantMessageIds": ["message-1"],
                "reasonCodes": ["name_not_in_directory"],
                "classifier": "test", "modelProfileId": "local", "modelName": "small",
            }
            first = gui_database.save_triage_segment(package, result, snapshot)
            self.assertEqual("pending_alignment", first["status"])
            self.assertEqual(["旧学生"], first["unmatchedStudentNames"])

            gui_database.archive_retired_student_identities([{
                "studentName": "旧学生",
                "lastMessageAt": "2025-01-01T09:01:00+08:00",
            }], 6)
            self.assertEqual(
                "retired_archived",
                gui_database.get_triage_segment("pkg-retired-1")["status"],
            )
            second = gui_database.save_triage_segment({
                **package,
                "id": "pkg-retired-2",
                "sourceWatermark": 2,
                "messages": [{"id": "message-2"}],
                "fingerprint": "sha256:retired-2",
            }, {
                **result,
                "relevantMessageIds": ["message-2"],
            }, snapshot)
            self.assertEqual("retired_archived", second["status"])

    def test_schema_initialization_is_safe_under_parallel_gui_requests(self):
        with tempfile.TemporaryDirectory() as directory, \
             patch.object(gui_database, "GUI_DATABASE_PATH", Path(directory) / "gui.sqlite3"):
            with ThreadPoolExecutor(max_workers=8) as executor:
                results = list(executor.map(
                    lambda _index: gui_database.list_candidates(), range(24)
                ))
        self.assertEqual([[] for _index in range(24)], results)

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

    def test_roster_suggestion_mapping_is_remembered_without_unarchiving_segment(self):
        with tempfile.TemporaryDirectory() as directory, \
             patch.object(gui_database, "GUI_DATABASE_PATH", Path(directory) / "gui.sqlite3"):
            snapshot = {
                "version": "snapshot-new-roster", "source": "test", "scope": {},
                "classes": [], "semesters": [], "sessions": [],
                "students": [{
                    "id": "student-1", "studentId": "S001",
                    "name": "张三", "classId": "class-1",
                }],
            }
            gui_database.save_directory_snapshot(snapshot)
            mapping = gui_database.save_source_identity_mapping(
                "source-1", "chat-1", "张三家长",
                snapshot["students"][0], snapshot["version"],
            )
            self.assertEqual("张三", mapping["studentName"])
            self.assertEqual(
                ["student-1"],
                gui_database.remembered_student_ids(
                    "source-1", "chat-1", "张三家长"
                ),
            )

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
            summary_payload = {
                "conversationId": "chat-summary", "conversationTitle": "摘要会话",
                "summary": "累计摘要", "deltaSummary": "新增摘要",
                "sourceMessageIds": ["message-1"],
                "evidence": [{"messageId": "message-1", "quote": "证据"}],
                "firstSequence": 0, "lastSequence": 0,
                "firstMessageAt": "2026-01-01T09:00:00+08:00",
                "lastMessageAt": "2026-01-01T09:00:00+08:00",
                "chunkFingerprint": "chunk-old", "cumulativeFingerprint": "all-old",
                "summaryVersion": "test-v1",
            }
            old_summary = gui_database.save_conversation_summary(summary_payload)
            latest_summary = gui_database.save_conversation_summary({
                **summary_payload, "chunkFingerprint": "chunk-new",
                "cumulativeFingerprint": "all-new", "lastSequence": 1,
                "sourceMessageIds": ["message-2"],
            })
            report = gui_database.save_summary_report({
                "periodType": "daily", "periodStart": "2026-01-01T00:00:00+08:00",
                "periodEnd": "2026-01-02T00:00:00+08:00", "timezone": "Asia/Shanghai",
                "title": "旧日报", "contentMarkdown": "# 旧日报\n",
                "summaryIds": [old_summary["id"]], "sourceFingerprint": "report-old",
            })
            old_timestamp = (datetime.now(timezone.utc) - timedelta(days=31)).isoformat()
            with gui_database.connect_gui() as connection:
                connection.execute(
                    "UPDATE extraction_candidates SET updated_at=? WHERE id IN (?, ?)",
                    (old_timestamp, ignored["id"], pending["id"]),
                )
                connection.execute(
                    "UPDATE conversation_summary_versions SET created_at=? WHERE id=?",
                    (old_timestamp, old_summary["id"]),
                )
                connection.execute(
                    "UPDATE summary_reports SET created_at=? WHERE id=?",
                    (old_timestamp, report["id"]),
                )

            self.assertEqual(3, gui_database.purge_terminal_candidates(30))
            self.assertEqual([pending["id"]], [item["id"] for item in gui_database.list_candidates()])
            self.assertEqual(
                [latest_summary["id"]],
                [item["id"] for item in gui_database.list_conversation_summaries(latest_only=False)],
            )
            self.assertEqual([], gui_database.list_summary_reports())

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
            gui_database.save_triage_watermark("source-1", 42)

            self.assertEqual(
                {
                    "candidates": 1, "mappings": 1, "snapshots": 1,
                    "summaries": 0, "reports": 0, "triageSegments": 0,
                },
                gui_database.delete_review_data(),
            )
            self.assertEqual([], gui_database.list_candidates())
            self.assertEqual([], gui_database.list_mappings())
            self.assertEqual([], gui_database.list_directory_snapshots())
            self.assertEqual(
                {"retentionDays": 90}, gui_database.load_settings()["privacy"]
            )
            self.assertEqual(0, gui_database.get_triage_watermark("source-1"))

    def test_triage_watermark_is_durable_and_monotonic(self):
        with tempfile.TemporaryDirectory() as directory, \
             patch.object(gui_database, "GUI_DATABASE_PATH", Path(directory) / "gui.sqlite3"):
            self.assertEqual(0, gui_database.get_triage_watermark("source-1"))
            self.assertEqual(120, gui_database.save_triage_watermark("source-1", 120))
            self.assertEqual(120, gui_database.save_triage_watermark("source-1", 80))
            self.assertEqual(120, gui_database.get_triage_watermark("source-1"))


if __name__ == "__main__":
    unittest.main()
