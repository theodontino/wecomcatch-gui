import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from wecomcatch import batch
from wecomcatch.batch import archive_pending
from wecomcatch.unread import RestoreUnreadError


class BatchTest(unittest.TestCase):
    def test_batch_entrypoint_exists(self):
        self.assertTrue(callable(archive_pending))

    def test_filtered_conversation_never_reaches_archive_workflow(self):
        config = {
            "conversation_filter": {
                "enabled": True,
                "include_title_patterns": [],
                "exclude_title_patterns": ["^系统消息$"],
                "exclude_subtitle_patterns": [],
            }
        }
        pending = [
            {
                "id": "system",
                "title": "系统消息",
                "subtitle": "自动推送",
                "identity_hint": "system",
                "row_index": 4,
            }
        ]
        with (
            TemporaryDirectory() as directory,
            patch.object(batch, "RUNS_DIR", Path(directory)),
            patch.object(batch, "pending_conversations", return_value=pending),
            patch.object(batch, "set_conversation_status") as set_status,
            patch.object(batch, "archive_conversation_row") as archive,
        ):
            report = archive_pending(0, config)

        set_status.assert_called_once_with("system", "ignored")
        archive.assert_not_called()
        self.assertEqual(0, report["task_count"])

    def test_reuses_one_conversation_index_for_the_batch(self):
        config = {
            "application_names": ["WeCom"],
            "conversation_filter": {
                "enabled": False,
                "include_title_patterns": [],
                "exclude_title_patterns": [],
                "exclude_subtitle_patterns": [],
            },
        }
        pending = [
            {"id": "a", "title": "A", "subtitle": "one", "identity_hint": "a", "row_index": 1},
            {"id": "b", "title": "B", "subtitle": "two", "identity_hint": "b", "row_index": 2},
        ]
        candidates = [
            {
                "id": "new-a",
                "title": "A",
                "subtitle": "one",
                "identity_hint": "a",
                "row_index": 1,
                "selected": True,
                "identity_ambiguous": False,
            },
            {
                "id": "new-b",
                "title": "B",
                "subtitle": "two",
                "identity_hint": "b",
                "row_index": 2,
                "selected": False,
                "identity_ambiguous": False,
            },
        ]

        def archive(row, config, expected_conversation, **kwargs):
            return {
                "conversation_id": expected_conversation["id"],
                "status": "complete",
                "report_path": f"row-{row}.json",
            }

        with (
            TemporaryDirectory() as directory,
            patch.object(batch, "RUNS_DIR", Path(directory)),
            patch.object(batch, "pending_conversations", return_value=pending),
            patch.object(
                batch, "_scan_candidates", return_value=(Path("index.json"), candidates)
            ) as scan,
            patch.object(batch, "archive_conversation_row", side_effect=archive) as archive_call,
            patch.object(batch, "select_existing_conversation") as restore,
            patch.object(
                batch,
                "normalize_wecom_window",
                return_value={
                    "changed": True,
                },
            ) as normalize_window,
            patch.object(batch, "restore_wecom_window") as restore_window,
        ):
            report = archive_pending(0, config)

        self.assertEqual("complete", report["status"])
        self.assertEqual(2, archive_call.call_count)
        self.assertEqual(2, scan.call_count)  # initial index plus one final restore refresh
        restore.assert_called_once()
        normalize_window.assert_called_once_with(config)
        restore_window.assert_called_once_with({"changed": True}, config)

    def test_originally_unread_conversation_is_restored_after_archive(self):
        config = {
            "application_names": ["WCGFakeWeCom"],
            "conversation_filter": {"enabled": False},
        }
        pending = [
            {
                "id": "a",
                "title": "虚构会话",
                "subtitle": "虚构预览",
                "identity_hint": "a",
                "row_index": 1,
                "unread_count_hint": 2,
            }
        ]
        candidates = [
            {
                **pending[0],
                "selected": False,
                "identity_ambiguous": False,
            }
        ]
        archived = {
            "conversation_id": "a",
            "status": "complete",
            "report_path": "synthetic.json",
        }
        with (
            TemporaryDirectory() as directory,
            patch.object(batch, "RUNS_DIR", Path(directory)),
            patch.object(batch, "pending_conversations", return_value=pending),
            patch.object(batch, "_scan_candidates", return_value=(Path("index.json"), candidates)),
            patch.object(batch, "normalize_wecom_window", return_value={}),
            patch.object(batch, "restore_wecom_window"),
            patch.object(batch, "restore_unread_requested", return_value=True),
            patch.object(batch, "archive_conversation_row", return_value=archived),
            patch.object(
                batch,
                "restore_conversation_unread",
                return_value={"ok": True, "restored": True, "already_unread": False},
            ) as restore_unread,
        ):
            report = archive_pending(0, config)

        self.assertEqual("complete", report["status"])
        self.assertEqual(1, report["restore_unread"]["restored"])
        self.assertEqual("restored", report["tasks"][0]["unread_restore"])
        restore_unread.assert_called_once_with(
            1,
            ["WCGFakeWeCom"],
            expected_title="虚构会话",
            expected_subtitle=None,
        )

    def test_unread_restore_failure_is_visible_but_does_not_rearchive(self):
        config = {
            "application_names": ["WCGFakeWeCom"],
            "conversation_filter": {"enabled": False},
        }
        pending = [
            {
                "id": "a",
                "title": "虚构会话",
                "subtitle": "虚构预览",
                "identity_hint": "a",
                "row_index": 1,
                "unread_count_hint": 1,
            }
        ]
        candidates = [
            {
                **pending[0],
                "selected": False,
                "identity_ambiguous": False,
            }
        ]
        archived = {
            "conversation_id": "a",
            "status": "complete",
            "report_path": "synthetic.json",
        }
        with (
            TemporaryDirectory() as directory,
            patch.object(batch, "RUNS_DIR", Path(directory)),
            patch.object(batch, "pending_conversations", return_value=pending),
            patch.object(batch, "_scan_candidates", return_value=(Path("index.json"), candidates)),
            patch.object(batch, "normalize_wecom_window", return_value={}),
            patch.object(batch, "restore_wecom_window"),
            patch.object(batch, "restore_unread_requested", return_value=True),
            patch.object(batch, "archive_conversation_row", return_value=archived) as archive,
            patch.object(
                batch,
                "restore_conversation_unread",
                side_effect=RestoreUnreadError("restore_unread_action_unavailable", "安全合成错误"),
            ),
        ):
            report = archive_pending(0, config)

        self.assertEqual(1, archive.call_count)
        self.assertEqual("partial", report["status"])
        self.assertEqual(1, report["restore_unread"]["failed"])
        self.assertEqual("partial", report["tasks"][0]["status"])
        self.assertEqual(
            "restore_unread_action_unavailable",
            report["tasks"][0]["unread_restore_error_code"],
        )

    def test_archive_failure_still_restores_original_unread_marker(self):
        config = {
            "application_names": ["WCGFakeWeCom"],
            "conversation_filter": {"enabled": False},
        }
        pending = [
            {
                "id": "a",
                "title": "虚构会话",
                "subtitle": "虚构预览",
                "identity_hint": "a",
                "row_index": 1,
                "unread_count_hint": 1,
            }
        ]
        candidates = [
            {
                **pending[0],
                "selected": False,
                "identity_ambiguous": False,
            }
        ]
        with (
            TemporaryDirectory() as directory,
            patch.object(batch, "RUNS_DIR", Path(directory)),
            patch.object(batch, "pending_conversations", return_value=pending),
            patch.object(batch, "_scan_candidates", return_value=(Path("index.json"), candidates)),
            patch.object(batch, "normalize_wecom_window", return_value={}),
            patch.object(batch, "restore_wecom_window"),
            patch.object(batch, "restore_unread_requested", return_value=True),
            patch.object(batch, "archive_conversation_row", side_effect=RuntimeError("synthetic")),
            patch.object(batch, "set_conversation_status"),
            patch.object(
                batch,
                "restore_conversation_unread",
                return_value={"ok": True, "restored": True, "already_unread": False},
            ) as restore_unread,
        ):
            report = archive_pending(0, config)

        self.assertEqual("failed", report["tasks"][0]["status"])
        self.assertEqual("restored", report["tasks"][0]["unread_restore"])
        restore_unread.assert_called_once()

    def test_stops_after_consecutive_structural_navigation_failures(self):
        config = {
            "application_names": ["WeCom"],
            "conversation_filter": {
                "enabled": False,
                "include_title_patterns": [],
                "exclude_title_patterns": [],
                "exclude_subtitle_patterns": [],
            },
            "batch": {"max_consecutive_navigation_failures": 2},
        }
        pending = [
            {"id": "a", "title": "A", "subtitle": "one", "identity_hint": "a", "row_index": 80},
            {"id": "b", "title": "B", "subtitle": "two", "identity_hint": "b", "row_index": 81},
            {"id": "c", "title": "C", "subtitle": "three", "identity_hint": "c", "row_index": 82},
        ]
        candidates = [
            {
                "id": "a",
                "title": "A",
                "subtitle": "one",
                "identity_hint": "a",
                "row_index": 80,
                "selected": True,
                "identity_ambiguous": False,
            },
            {
                "id": "b",
                "title": "B",
                "subtitle": "two",
                "identity_hint": "b",
                "row_index": 81,
                "selected": False,
                "identity_ambiguous": False,
            },
            {
                "id": "c",
                "title": "C",
                "subtitle": "three",
                "identity_hint": "c",
                "row_index": 82,
                "selected": False,
                "identity_ambiguous": False,
            },
        ]
        with (
            TemporaryDirectory() as directory,
            patch.object(batch, "RUNS_DIR", Path(directory)),
            patch.object(batch, "pending_conversations", return_value=pending),
            patch.object(batch, "_scan_candidates", return_value=(Path("index.json"), candidates)),
            patch.object(
                batch,
                "archive_conversation_row",
                side_effect=RuntimeError("Conversation row is outside the guarded table"),
            ),
            patch.object(batch, "set_conversation_status"),
            patch.object(batch, "select_existing_conversation"),
        ):
            report = archive_pending(0, config)

        self.assertEqual("partial", report["status"])
        self.assertEqual("consecutive_navigation_failures", report["stopped_reason"])
        self.assertEqual(2, len(report["tasks"]))

    def test_single_failure_is_checkpointed_and_remaining_tasks_continue(self):
        config = {
            "application_names": ["WeCom"],
            "conversation_filter": {
                "enabled": False,
                "include_title_patterns": [],
                "exclude_title_patterns": [],
                "exclude_subtitle_patterns": [],
            },
        }
        pending = [
            {"id": "a", "title": "A", "subtitle": "one", "identity_hint": "a", "row_index": 1},
            {"id": "b", "title": "B", "subtitle": "two", "identity_hint": "b", "row_index": 2},
            {"id": "c", "title": "C", "subtitle": "three", "identity_hint": "c", "row_index": 3},
        ]
        candidates = [
            {**task, "selected": task["id"] == "a", "identity_ambiguous": False} for task in pending
        ]

        def archive(_row, _config, expected_conversation, **_kwargs):
            if expected_conversation["id"] == "a":
                raise RuntimeError("history loading timed out")
            return {
                "conversation_id": expected_conversation["id"],
                "status": "complete",
                "report_path": f"row-{expected_conversation['id']}.json",
            }

        with (
            TemporaryDirectory() as directory,
            patch.object(batch, "RUNS_DIR", Path(directory)),
            patch.object(batch, "pending_conversations", return_value=pending),
            patch.object(batch, "_scan_candidates", return_value=(Path("index.json"), candidates)),
            patch.object(batch, "archive_conversation_row", side_effect=archive) as archive_call,
            patch.object(batch, "set_conversation_status") as set_status,
            patch.object(batch, "select_existing_conversation"),
            patch.object(batch, "normalize_wecom_window", return_value={"changed": False}),
            patch.object(batch, "restore_wecom_window"),
        ):
            report = archive_pending(0, config)

        self.assertEqual("partial", report["status"])
        self.assertEqual(
            ["failed", "complete", "complete"], [item["status"] for item in report["tasks"]]
        )
        self.assertEqual("saved", report["tasks"][0]["failure_checkpoint"])
        self.assertEqual(3, archive_call.call_count)
        set_status.assert_called_once_with("a", "failed")


if __name__ == "__main__":
    unittest.main()
