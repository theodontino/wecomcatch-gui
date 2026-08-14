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
        # Use a per-test GUI DB path so the gui_database singleton does not reuse
        # an earlier file. The patch must be applied before initialize_gui_database
        # so the new path is what gets registered.
        self.gui_path = root / f"gui-{id(self)}.sqlite3"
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
                     '2026-07-22T10:00:00+08:00', 0, 'complete'),
                    ('chat-2', '李四家长', '', 1, '2026-07-22T11:00:00+08:00',
                     '2026-07-22T11:00:00+08:00', 0, 'complete'),
                    ('chat-3', '王五家长', '', 1, '2026-07-22T12:00:00+08:00',
                     '2026-07-22T12:00:00+08:00', 0, 'complete');
                INSERT INTO messages VALUES
                    ('message-1', 'chat-1', 0, '2026-07-22T09:00:00+08:00',
                     '2026-07-22T09:00:00+08:00', '家长', 'incoming', '最近学习更主动。'),
                    ('message-2', 'chat-1', 1, '2026-07-22T09:05:00+08:00',
                     '2026-07-22T09:05:00+08:00', '老师', 'outgoing', '会继续观察。'),
                    ('message-3', 'chat-2', 0, '2026-07-22T11:00:00+08:00',
                     '2026-07-22T11:00:00+08:00', '家长', 'incoming', '明天请假。'),
                    ('message-4', 'chat-3', 0, '2026-07-22T12:00:00+08:00',
                     '2026-07-22T12:00:00+08:00', '家长', 'incoming', '收到。');
            """)
        self.archive_patch = patch.object(summary_service, "DATABASE_PATH", self.archive_path)
        self.gui_path_patch = patch.object(gui_database, "GUI_DATABASE_PATH", self.gui_path)
        self.gui_db_path_patch = patch.object(summary_service, "GUI_DATABASE_PATH", self.gui_path)
        self.archive_patch.start()
        self.gui_path_patch.start()
        self.gui_db_path_patch.start()
        # Initialize the GUI DB and seed triage decisions used by the scope filter.
        gui_database.initialize_gui_database()
        with gui_database.connect_gui() as connection:
            connection.executemany(
                """INSERT INTO triage_segments
                   (id, source_id, source_watermark, conversation_id, conversation_title,
                    message_ids_json, fingerprint, decision, status, reason_codes_json,
                    classifier, created_at, updated_at, deferred_at, trashed_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                [
                    (
                        f"seg-feedback-{id(self)}",
                        "src-1",
                        0,
                        "chat-1",
                        "张三家长",
                        '["message-1"]',
                        f"fp-1-{id(self)}",
                        "student_related",
                        "ready_delivery",
                        '["feedback_category_parent_concern"]',
                        "semantic-feedback-triage-v3",
                        "2026-07-22T09:00:00+08:00",
                        "2026-07-22T09:00:00+08:00",
                        None,
                        None,
                    ),
                    (
                        f"seg-operational-{id(self)}",
                        "src-1",
                        0,
                        "chat-2",
                        "李四家长",
                        '["message-3"]',
                        f"fp-2-{id(self)}",
                        "other_important",
                        "ready_delivery",
                        '["operational_notice"]',
                        "semantic-feedback-triage-v3",
                        "2026-07-22T11:00:00+08:00",
                        "2026-07-22T11:00:00+08:00",
                        None,
                        None,
                    ),
                    (
                        f"seg-trashed-{id(self)}",
                        "src-1",
                        0,
                        "chat-3",
                        "王五家长",
                        '["message-4"]',
                        f"fp-3-{id(self)}",
                        "student_related",
                        "archived_only",
                        '["generic_acknowledgement"]',
                        "semantic-feedback-triage-v3",
                        "2026-07-22T12:00:00+08:00",
                        "2026-07-22T12:00:00+08:00",
                        None,
                        "2026-07-22T12:00:00+08:00",
                    ),
                ],
            )

    def tearDown(self):
        self.gui_db_path_patch.stop()
        self.gui_path_patch.stop()
        self.archive_patch.stop()
        # Forget the per-test path so the singleton does not leak across tests.
        gui_database._INITIALIZED_DATABASES.discard(str(self.gui_path.resolve()))
        self.temp.cleanup()

    def test_incremental_watermark_and_history_invalidation(self):
        first = summary_service.incremental_summary_plan("chat-1")
        gui_database.save_conversation_summary(
            {
                "conversationId": "chat-1",
                "conversationTitle": "张三家长",
                "summary": "累计摘要",
                "deltaSummary": "首次摘要",
                "sourceMessageIds": ["message-1", "message-2"],
                "evidence": [{"messageId": "message-1", "quote": "更主动"}],
                "firstSequence": 0,
                "lastSequence": 1,
                "firstMessageAt": "2026-07-22T09:00:00+08:00",
                "lastMessageAt": "2026-07-22T09:05:00+08:00",
                "chunkFingerprint": first["chunkFingerprint"],
                "cumulativeFingerprint": first["cumulativeFingerprint"],
                "summaryVersion": summary_service.SUMMARY_VERSION,
            }
        )
        self.assertEqual(
            0, summary_service.incremental_summary_plan("chat-1")["pendingMessageCount"]
        )

        with sqlite3.connect(self.archive_path) as connection:
            connection.execute(
                "INSERT INTO messages VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    "message-chat1-extra",
                    "chat-1",
                    2,
                    "2026-07-22T10:00:00+08:00",
                    "2026-07-22T10:00:00+08:00",
                    "家长",
                    "incoming",
                    "今晚会完成复习。",
                ),
            )
        incremental = summary_service.incremental_summary_plan("chat-1")
        self.assertEqual(["message-chat1-extra"], [item["id"] for item in incremental["messages"]])
        self.assertIsNone(incremental["invalidationReason"])

        with sqlite3.connect(self.archive_path) as connection:
            connection.execute("UPDATE messages SET content='历史消息已修正' WHERE id='message-1'")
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
                    "message-chat1-next-day",
                    "chat-1",
                    2,
                    "2026-07-23T08:00:00+08:00",
                    "2026-07-23T08:00:00+08:00",
                    "家长",
                    "incoming",
                    "第二天的新消息。",
                ),
            )
        full = summary_service.incremental_summary_plan("chat-1")
        self.assertEqual(2, full["estimatedChunkCount"])
        self.assertEqual(["message-1", "message-2"], [item["id"] for item in full["messages"]])
        recent = summary_service.incremental_summary_plan("chat-1", start_date="2026-07-23")
        self.assertEqual(["message-chat1-next-day"], [item["id"] for item in recent["messages"]])

    def test_existing_watermark_does_not_skip_messages_with_new_start_date(self):
        first = summary_service.incremental_summary_plan("chat-1", scope="all")
        gui_database.save_conversation_summary(
            {
                "conversationId": "chat-1",
                "conversationTitle": "张三家长",
                "summary": "已有摘要",
                "deltaSummary": "已有摘要",
                "sourceMessageIds": ["message-1", "message-2"],
                "evidence": [{"messageId": "message-1", "quote": "更主动"}],
                "firstSequence": 0,
                "lastSequence": 1,
                "firstMessageAt": "2026-07-22T09:00:00+08:00",
                "lastMessageAt": "2026-07-22T09:05:00+08:00",
                "chunkFingerprint": first["chunkFingerprint"],
                "cumulativeFingerprint": first["cumulativeFingerprint"],
                "poolFingerprint": first["poolFingerprint"],
                "summaryVersion": summary_service.SUMMARY_VERSION,
                "scope": "all",
            }
        )
        with sqlite3.connect(self.archive_path) as connection:
            connection.executemany(
                "INSERT INTO messages VALUES (?, 'chat-1', ?, ?, ?, '家长', 'incoming', ?)",
                [
                    (
                        "middle",
                        2,
                        "2026-07-23T09:00:00+08:00",
                        "2026-07-23T09:00:00+08:00",
                        "中间消息",
                    ),
                    (
                        "later",
                        3,
                        "2026-07-24T09:00:00+08:00",
                        "2026-07-24T09:00:00+08:00",
                        "较晚消息",
                    ),
                ],
            )
        plan = summary_service.incremental_summary_plan(
            "chat-1", scope="all", start_date="2026-07-24"
        )
        self.assertEqual("middle", plan["messages"][0]["id"])

    def test_end_date_never_advances_past_an_excluded_sequence(self):
        first = summary_service.incremental_summary_plan("chat-1", scope="all")
        gui_database.save_conversation_summary(
            {
                "conversationId": "chat-1",
                "conversationTitle": "张三家长",
                "summary": "已有摘要",
                "deltaSummary": "已有摘要",
                "sourceMessageIds": ["message-1", "message-2"],
                "evidence": [],
                "firstSequence": 0,
                "lastSequence": 1,
                "chunkFingerprint": first["chunkFingerprint"],
                "cumulativeFingerprint": first["cumulativeFingerprint"],
                "poolFingerprint": first["poolFingerprint"],
                "summaryVersion": summary_service.SUMMARY_VERSION,
                "scope": "all",
            }
        )
        with sqlite3.connect(self.archive_path) as connection:
            connection.executemany(
                "INSERT INTO messages VALUES (?, 'chat-1', ?, ?, ?, '家长', 'incoming', ?)",
                [
                    (
                        "later-date",
                        2,
                        "2026-07-25T09:00:00+08:00",
                        "2026-07-25T09:00:00+08:00",
                        "后日期",
                    ),
                    (
                        "earlier-date",
                        3,
                        "2026-07-24T09:00:00+08:00",
                        "2026-07-24T09:00:00+08:00",
                        "早日期",
                    ),
                ],
            )

        bounded = summary_service.incremental_summary_plan(
            "chat-1", scope="all", end_date="2026-07-24"
        )
        self.assertEqual([], bounded["messages"])
        self.assertEqual(0, bounded["pendingMessageCount"])
        unbounded = summary_service.incremental_summary_plan("chat-1", scope="all")
        self.assertEqual("later-date", unbounded["messages"][0]["id"])

    def test_list_summary_targets_respects_scope_and_trashed(self):
        feedback_only = summary_service.list_summary_targets(limit=50, scope="feedback_only")
        ids_feedback = sorted(item["conversationId"] for item in feedback_only)
        self.assertEqual(["chat-1"], ids_feedback)
        self.assertEqual("feedback_only", feedback_only[0]["scope"])
        self.assertTrue(feedback_only[0]["inScope"])

        important = summary_service.list_summary_targets(limit=50, scope="important")
        ids_important = sorted(item["conversationId"] for item in important)
        # Important uses the concrete message union; trashed segments are not eligible.
        self.assertEqual(["chat-1", "chat-2"], ids_important)

        everything = summary_service.list_summary_targets(limit=50, scope="all")
        ids_all = sorted(item["conversationId"] for item in everything)
        # All archive text remains eligible; triage trash does not remove it from this scope.
        self.assertEqual(["chat-1", "chat-2", "chat-3"], ids_all)

    def test_generate_period_report_filters_by_scope(self):
        with patch.object(
            summary_service,
            "run_openai_compatible_summary",
            return_value={
                "summary": "家长反馈学习更主动。",
                "deltaSummary": "反馈更主动。",
                "evidence": [{"messageId": "message-1", "quote": "更主动"}],
            },
        ):
            summary_service.summarize_incremental_conversation(
                "chat-1", {"model": "test-model"}, True
            )
            summary_service.summarize_incremental_conversation(
                "chat-2", {"model": "test-model"}, True
            )

        feedback_only = summary_service.generate_period_report(
            "daily", "2026-07-22", scope="feedback_only"
        )
        self.assertEqual("feedback_only", feedback_only["scope"])
        self.assertIn("张三家长", feedback_only["contentMarkdown"])
        self.assertNotIn("李四家长", feedback_only["contentMarkdown"])

        important = summary_service.generate_period_report("daily", "2026-07-22", scope="important")
        self.assertIn("张三家长", important["contentMarkdown"])
        self.assertIn("李四家长", important["contentMarkdown"])
        self.assertNotIn("王五家长", important["contentMarkdown"])

        with self.assertRaises(ValueError):
            summary_service.generate_period_report("daily", "2026-07-22", scope="bogus")


if __name__ == "__main__":
    unittest.main()
