import tempfile
import unittest
from pathlib import Path
from subprocess import CompletedProcess
from unittest.mock import patch

from wecomcatch import drafting, gui_database


class FakeLease:
    def __enter__(self):
        return self

    def __exit__(self, _exc_type, _exc_value, _traceback):
        return None


class DraftAuthorizationTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path_patch = patch.object(
            gui_database, "GUI_DATABASE_PATH", Path(self.temp.name) / "gui.sqlite3"
        )
        self.path_patch.start()

    def tearDown(self):
        self.path_patch.stop()
        self.temp.cleanup()

    def test_first_enable_requires_one_time_acknowledgement(self):
        with self.assertRaisesRegex(drafting.DraftOperationError, "首次启用"):
            drafting.save_draft_operation_settings(True)

        enabled = drafting.save_draft_operation_settings(True, acknowledge=True)
        self.assertTrue(enabled["draftInsertionEnabled"])
        self.assertEqual("draft-fill-v1", enabled["draftAuthorizationVersion"])
        self.assertFalse(enabled["messageSendingEnabled"])

        drafting.save_draft_operation_settings(False)
        reenabled = drafting.save_draft_operation_settings(True)
        self.assertTrue(reenabled["draftInsertionEnabled"])


class DraftNativeBridgeTest(unittest.TestCase):
    def test_draft_uses_stdin_and_never_appears_in_process_arguments(self):
        completed = CompletedProcess(
            args=[],
            returncode=0,
            stdout='{"ok":true,"draft_length":4,"message_sent":false}',
            stderr="",
        )
        with (
            patch.object(drafting, "build_draft_tool", return_value=Path("/tmp/axdraft")),
            patch.object(drafting.subprocess, "run", return_value=completed) as run,
        ):
            result = drafting.fill_current_composer("测试草稿", "虚构家长", ["WeCom"])

        self.assertFalse(result["message_sent"])
        self.assertEqual(
            ["/tmp/axdraft", "--expected-title", "虚构家长", "WeCom"],
            run.call_args.args[0],
        )
        self.assertEqual("测试草稿", run.call_args.kwargs["input"])
        self.assertNotIn("测试草稿", run.call_args.args[0])

    def test_existing_wecom_draft_is_never_overwritten(self):
        completed = CompletedProcess(
            args=[],
            returncode=3,
            stdout='{"ok":false,"code":"existing_draft_present"}',
            stderr="",
        )
        with (
            patch.object(drafting, "build_draft_tool", return_value=Path("/tmp/axdraft")),
            patch.object(drafting.subprocess, "run", return_value=completed),
        ):
            with self.assertRaisesRegex(drafting.DraftOperationError, "未覆盖") as raised:
                drafting.fill_current_composer("新草稿", "虚构家长", ["WeCom"])

        self.assertEqual("existing_draft_present", raised.exception.code)


class DraftWorkflowTest(unittest.TestCase):
    def test_missing_archive_target_is_an_item_error(self):
        with (
            patch.object(
                drafting,
                "draft_operation_settings",
                return_value={"draftInsertionEnabled": True},
            ),
            patch.object(drafting, "get_conversation_state", side_effect=ValueError("missing")),
        ):
            with self.assertRaisesRegex(drafting.DraftOperationError, "归档会话不存在") as raised:
                drafting.fill_conversation_draft("missing", "测试草稿", config={})

        self.assertEqual("conversation_not_found", raised.exception.code)

    def test_authorized_fill_revalidates_and_selects_the_target(self):
        target = {
            "id": "ax-safe",
            "title": "虚构家长",
            "subtitle": "上次预览",
            "identity_hint": "virtual\x001",
            "row_index": 7,
            "visible_time": "10:30",
            "unread_count_hint": 0,
            "is_filtered": False,
        }
        resolved = {**target, "row_index": 9, "identity_ambiguous": False}
        config = {
            "application_names": ["WeCom"],
            "source_profile": {"id": "test-profile"},
            "sidebar_scan": {"settle_seconds": 0.08, "overlap_rows": 2},
            "conversation_navigation": {"sidebar_settle_seconds": 0.25},
        }
        with (
            patch.object(
                drafting,
                "draft_operation_settings",
                return_value={"draftInsertionEnabled": True},
            ),
            patch.object(drafting, "get_conversation_state", return_value=target),
            patch.object(
                drafting.WeComControlLease, "acquire", return_value=FakeLease()
            ) as acquire,
            patch.object(drafting, "scan_conversation_rows", return_value={"rows": []}),
            patch.object(drafting, "conversation_candidates_from_rows", return_value=[resolved]),
            patch.object(drafting, "resolve_conversation_candidate", return_value=resolved),
            patch.object(drafting, "select_existing_conversation") as select,
            patch.object(
                drafting, "fill_current_composer", return_value={"draft_length": 4}
            ) as fill,
            patch.object(drafting.time, "sleep"),
        ):
            result = drafting.fill_conversation_draft("ax-safe", "测试草稿", config=config)

        acquire.assert_called_once_with("test-profile:draft-fill")
        select.assert_called_once_with(9, ["WeCom"], expected_title="虚构家长")
        fill.assert_called_once_with("测试草稿", "虚构家长", ["WeCom"])
        self.assertFalse(result["messageSent"])

    def test_ambiguous_same_title_stops_before_selection(self):
        target = {
            "id": "ax-unsafe",
            "title": "同名家长",
            "subtitle": None,
            "identity_hint": "same\x001",
            "row_index": 1,
            "visible_time": None,
            "unread_count_hint": 0,
            "is_filtered": False,
        }
        resolved = {**target, "identity_ambiguous": True}
        config = {
            "application_names": ["WeCom"],
            "sidebar_scan": {},
            "conversation_navigation": {},
        }
        with (
            patch.object(
                drafting,
                "draft_operation_settings",
                return_value={"draftInsertionEnabled": True},
            ),
            patch.object(drafting, "get_conversation_state", return_value=target),
            patch.object(drafting.WeComControlLease, "acquire", return_value=FakeLease()),
            patch.object(drafting, "scan_conversation_rows", return_value={"rows": []}),
            patch.object(drafting, "conversation_candidates_from_rows", return_value=[resolved]),
            patch.object(drafting, "resolve_conversation_candidate", return_value=resolved),
            patch.object(drafting, "select_existing_conversation") as select,
        ):
            with self.assertRaisesRegex(drafting.DraftOperationError, "同名会话"):
                drafting.fill_conversation_draft("ax-unsafe", "测试草稿", config=config)

        select.assert_not_called()


if __name__ == "__main__":
    unittest.main()
