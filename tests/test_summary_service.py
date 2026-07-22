import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from wecomcatch import gui_database, summary_service


class SummaryServiceTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        self.archive_path = root / "archive.sqlite3"
        self.gui_path = root / "gui.sqlite3"
        with sqlite3.connect(self.archive_path) as connection:
            connection.executescript("""
                CREATE TABLE conversation_current_state (
                    id TEXT PRIMARY KEY, title TEXT, subtitle TEXT, message_count INTEGER,
                    last_archived_at TEXT, last_seen_at TEXT, is_filtered INTEGER,
                    archive_status TEXT
                );
                CREATE TABLE messages (
                    id TEXT PRIMARY KEY, conversation_id TEXT, sequence_order INTEGER,
                    sent_at TEXT, created_at TEXT, sender TEXT, direction TEXT, content TEXT
                );
                INSERT INTO conversation_current_state VALUES
                    ('chat-1', '张三家长', '', 2, '2026-07-22T10:00:00+08:00',
                     '2026-07-22T10:00:00+08:00', 0, 'complete');
                INSERT INTO messages VALUES
                    ('message-1', 'chat-1', 0, '2026-07-22T09:00:00+08:00',
                     '2026-07-22T09:00:00+08:00', '家长', 'incoming', '最近学习更主动。'),
                    ('message-2', 'chat-1', 1, '2026-07-22T09:05:00+08:00',
                     '2026-07-22T09:05:00+08:00', '老师', 'outgoing', '会继续观察。');
            """)
        self.archive_patch = patch.object(summary_service, "DATABASE_PATH", self.archive_path)
        self.gui_patch = patch.object(gui_database, "GUI_DATABASE_PATH", self.gui_path)
        self.archive_patch.start()
        self.gui_patch.start()

    def tearDown(self):
        self.gui_patch.stop()
        self.archive_patch.stop()
        self.temp.cleanup()

    def test_incremental_watermark_and_history_invalidation(self):
        first = summary_service.incremental_summary_plan("chat-1")
        gui_database.save_conversation_summary({
            "conversationId": "chat-1", "conversationTitle": "张三家长",
            "summary": "累计摘要", "deltaSummary": "首次摘要",
            "sourceMessageIds": ["message-1", "message-2"],
            "evidence": [{"messageId": "message-1", "quote": "更主动"}],
            "firstSequence": 0, "lastSequence": 1,
            "firstMessageAt": "2026-07-22T09:00:00+08:00",
            "lastMessageAt": "2026-07-22T09:05:00+08:00",
            "chunkFingerprint": first["chunkFingerprint"],
            "cumulativeFingerprint": first["cumulativeFingerprint"],
            "summaryVersion": summary_service.SUMMARY_VERSION,
        })
        self.assertEqual(0, summary_service.incremental_summary_plan("chat-1")["pendingMessageCount"])

        with sqlite3.connect(self.archive_path) as connection:
            connection.execute(
                "INSERT INTO messages VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    "message-3", "chat-1", 2, "2026-07-22T10:00:00+08:00",
                    "2026-07-22T10:00:00+08:00", "家长", "incoming", "今晚会完成复习。",
                ),
            )
        incremental = summary_service.incremental_summary_plan("chat-1")
        self.assertEqual(["message-3"], [item["id"] for item in incremental["messages"]])
        self.assertIsNone(incremental["invalidationReason"])

        with sqlite3.connect(self.archive_path) as connection:
            connection.execute(
                "UPDATE messages SET content='历史消息已修正' WHERE id='message-1'"
            )
        rebuilt = summary_service.incremental_summary_plan("chat-1")
        self.assertEqual("archived_message_history_changed", rebuilt["invalidationReason"])
        self.assertEqual("message-1", rebuilt["messages"][0]["id"])

    def test_summary_generation_persists_evidence_and_report_exports(self):
        model_result = {
            "summary": "学生最近学习更主动，老师会继续观察。",
            "deltaSummary": "家长反馈学习更主动。",
            "evidence": [{"messageId": "message-1", "quote": "学习更主动"}],
        }
        with patch.object(
            summary_service, "run_openai_compatible_summary", return_value=model_result
        ) as model:
            result = summary_service.summarize_incremental_conversation(
                "chat-1", {"model": "test-model"}, True
            )
        self.assertEqual("summarized", result["status"])
        self.assertEqual(1, result["summary"]["lastSequence"])
        model.assert_called_once()

        report = summary_service.generate_period_report("daily", "2026-07-22")
        self.assertIn("家长反馈学习更主动", report["contentMarkdown"])
        export_root = Path(self.temp.name) / "exports"
        with patch.object(summary_service, "EXPORTS_DIR", export_root):
            exported = summary_service.export_summary_report(report)
        self.assertTrue(Path(exported["markdownPath"]).exists())
        self.assertTrue(Path(exported["jsonPath"]).exists())

    def test_initial_plan_respects_day_boundaries_and_start_date(self):
        with sqlite3.connect(self.archive_path) as connection:
            connection.execute(
                "INSERT INTO messages VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    "message-3", "chat-1", 2, "2026-07-23T08:00:00+08:00",
                    "2026-07-23T08:00:00+08:00", "家长", "incoming", "第二天的新消息。",
                ),
            )
        full = summary_service.incremental_summary_plan("chat-1")
        self.assertEqual(2, full["estimatedChunkCount"])
        self.assertEqual(
            ["message-1", "message-2"], [item["id"] for item in full["messages"]]
        )
        recent = summary_service.incremental_summary_plan(
            "chat-1", start_date="2026-07-23"
        )
        self.assertEqual(["message-3"], [item["id"] for item in recent["messages"]])


if __name__ == "__main__":
    unittest.main()
