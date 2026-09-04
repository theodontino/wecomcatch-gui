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

    def test_native_timeout_becomes_a_retryable_draft_error(self):
        with (
            patch.object(drafting, "build_draft_tool", return_value=Path("/tmp/axdraft")),
            patch.object(
                drafting.subprocess,
                "run",
                side_effect=drafting.subprocess.TimeoutExpired("axdraft", 5),
            ),
        ):
            with self.assertRaisesRegex(drafting.DraftOperationError, "响应超时") as raised:
                drafting.fill_current_composer("测试草稿", "虚构家长", ["WeCom"])

        self.assertEqual("draft_helper_timeout", raised.exception.code)
        self.assertTrue(raised.exception.retryable)

    def test_composer_readiness_retries_only_transient_errors(self):
        transient = drafting.DraftOperationError("composer_not_found", "not ready", retryable=True)
        with (
            patch.object(
                drafting,
                "fill_current_composer",
                side_effect=[transient, transient, {"draft_length": 4}],
            ) as fill,
            patch.object(drafting.time, "sleep") as sleep,
        ):
            result = drafting._fill_current_composer_when_ready("测试草稿", "虚构家长", ["WeCom"])

        self.assertEqual(4, result["draft_length"])
        self.assertEqual(3, fill.call_count)
        self.assertEqual(2, sleep.call_count)

    def test_composer_readiness_does_not_retry_existing_draft(self):
        occupied = drafting.DraftOperationError("existing_draft_present", "occupied")
        with (
            patch.object(drafting, "fill_current_composer", side_effect=occupied) as fill,
            patch.object(drafting.time, "sleep") as sleep,
        ):
            with self.assertRaises(drafting.DraftOperationError):
                drafting._fill_current_composer_when_ready("测试草稿", "虚构家长", ["WeCom"])

        fill.assert_called_once()
        sleep.assert_not_called()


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

    def test_authorized_fill_uses_bounded_live_row_and_revalidates_title(self):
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
        config = {
            "application_names": ["WeCom"],
            "source_profile": {"id": "test-profile"},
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
            patch.object(drafting, "normalize_wecom_window") as normalize,
            patch.object(drafting, "select_existing_conversation") as select,
            patch.object(
                drafting, "fill_current_composer", return_value={"draft_length": 4}
            ) as fill,
            patch.object(drafting.time, "sleep"),
        ):
            result = drafting.fill_conversation_draft(
                "ax-safe",
                "测试草稿",
                config=config,
                live_row_index=12,
            )

        acquire.assert_called_once_with("test-profile:draft-fill")
        normalize.assert_called_once_with(config)
        select.assert_called_once_with(
            12,
            ["WeCom"],
            expected_title="虚构家长",
            expected_subtitle=None,
        )
        fill.assert_called_once_with("测试草稿", "虚构家长", ["WeCom"])
        self.assertFalse(result["messageSent"])
        self.assertFalse(result["targetVerified"])
        self.assertTrue(result["teacherVerificationRequired"])

    def test_missing_live_row_expands_from_50_to_150(self):
        target = {
            "id": "ax-unsafe",
            "title": "虚构家长",
            "subtitle": "当前预览",
            "visible_time": None,
            "unread_count_hint": 0,
            "is_filtered": False,
        }
        payload = {
            "rows": [
                {
                    "row_index": 8,
                    "selected": False,
                    "fields": [
                        {"role": "AXStaticText", "text": "虚构家长"},
                        {"role": "AXStaticText", "text": "当前预览"},
                    ],
                }
            ],
            "total_row_count": 81,
        }
        empty_payload = {"rows": [], "total_row_count": 81}
        config = {
            "application_names": ["WeCom"],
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
            patch.object(
                drafting, "read_conversation_rows", side_effect=[empty_payload, payload]
            ) as read,
            patch.object(drafting, "select_existing_conversation") as select,
            patch.object(
                drafting, "_fill_current_composer_when_ready", return_value={"draft_length": 4}
            ) as fill,
            patch.object(drafting.time, "sleep"),
        ):
            result = drafting.fill_conversation_draft("ax-unsafe", "测试草稿", config=config)

        self.assertEqual(
            [
                ((["WeCom"],), {"visible_only": False, "max_rows": 50}),
                ((["WeCom"],), {"visible_only": False, "max_rows": 150}),
            ],
            read.call_args_list,
        )
        select.assert_called_once_with(
            8, ["WeCom"], expected_title="虚构家长", expected_subtitle="当前预览"
        )
        fill.assert_called_once_with("测试草稿", "虚构家长", ["WeCom"])
        self.assertFalse(result["messageSent"])

    def test_recent_match_reads_only_first_50_rows_once(self):
        target = {
            "id": "ax-safe",
            "title": "虚构家长",
            "subtitle": "上次预览",
            "is_filtered": False,
        }
        payload = {
            "rows": [
                {
                    "row_index": 12,
                    "selected": False,
                    "fields": [
                        {"role": "AXStaticText", "text": "虚构家长"},
                        {"role": "AXStaticText", "text": "上次预览"},
                    ],
                }
            ],
            "total_row_count": 565,
        }
        config = {
            "application_names": ["WeCom"],
            "source_profile": {"id": "test-profile"},
        }
        with (
            patch.object(drafting.WeComControlLease, "acquire", return_value=FakeLease()),
            patch.object(drafting, "read_conversation_rows", return_value=payload) as read,
            patch.object(drafting, "get_conversation_state", return_value=target),
        ):
            result = drafting.match_recent_conversations(["ax-safe"], config=config)

        read.assert_called_once_with(["WeCom"], visible_only=False, max_rows=50)
        self.assertEqual(50, result["limit"])
        self.assertEqual("recent", result["scope"])
        self.assertEqual(565, result["totalRowCount"])
        self.assertEqual("ready", result["matches"][0]["status"])
        self.assertEqual(12, result["matches"][0]["rowIndex"])

    def test_visible_match_does_not_expand_or_scroll(self):
        target = {"id": "ax-safe", "title": "虚构家长", "subtitle": None}
        payload = {
            "rows": [
                {
                    "row_index": 2,
                    "selected": False,
                    "fields": [{"role": "AXStaticText", "text": "虚构家长"}],
                }
            ],
            "total_row_count": 565,
        }
        config = {"application_names": ["WeCom"], "source_profile": {"id": "test-profile"}}
        with (
            patch.object(drafting.WeComControlLease, "acquire", return_value=FakeLease()),
            patch.object(drafting, "read_conversation_rows", return_value=payload) as read,
            patch.object(drafting, "get_conversation_state", return_value=target),
        ):
            result = drafting.match_recent_conversations(
                ["ax-safe"], config=config, visible_only=True
            )

        read.assert_called_once_with(["WeCom"], visible_only=True, max_rows=None)
        self.assertEqual("visible", result["scope"])
        self.assertEqual(1, result["limit"])

    def test_extended_match_reads_only_first_150_rows(self):
        target = {"id": "ax-safe", "title": "前 150 行家长", "subtitle": None}
        payload = {
            "rows": [
                {
                    "row_index": 104,
                    "selected": False,
                    "fields": [{"role": "AXStaticText", "text": "前 150 行家长"}],
                }
            ],
            "total_row_count": 565,
        }
        config = {"application_names": ["WeCom"], "source_profile": {"id": "test-profile"}}
        with (
            patch.object(drafting.WeComControlLease, "acquire", return_value=FakeLease()),
            patch.object(drafting, "read_conversation_rows", return_value=payload) as read,
            patch.object(drafting, "get_conversation_state", return_value=target),
        ):
            result = drafting.match_recent_conversations(["ax-safe"], config=config, row_limit=150)

        read.assert_called_once_with(["WeCom"], visible_only=False, max_rows=150)
        self.assertEqual("extended", result["scope"])
        self.assertEqual(150, result["limit"])
        self.assertEqual(104, result["matches"][0]["rowIndex"])

    def test_expanded_match_reads_only_first_250_rows(self):
        target = {"id": "ax-safe", "title": "前 250 行家长", "subtitle": None}
        payload = {
            "rows": [
                {
                    "row_index": 204,
                    "selected": False,
                    "fields": [{"role": "AXStaticText", "text": "前 250 行家长"}],
                }
            ],
            "total_row_count": 565,
        }
        config = {"application_names": ["WeCom"], "source_profile": {"id": "test-profile"}}
        with (
            patch.object(drafting.WeComControlLease, "acquire", return_value=FakeLease()),
            patch.object(drafting, "read_conversation_rows", return_value=payload) as read,
            patch.object(drafting, "get_conversation_state", return_value=target),
        ):
            result = drafting.match_recent_conversations(["ax-safe"], config=config, row_limit=250)

        read.assert_called_once_with(["WeCom"], visible_only=False, max_rows=250)
        self.assertEqual(250, result["limit"])
        self.assertEqual("expanded", result["scope"])
        self.assertEqual(204, result["matches"][0]["rowIndex"])

    def test_automatic_fill_expands_50_150_250_as_needed(self):
        target = {
            "id": "ax-unsafe",
            "title": "前 250 行家长",
            "subtitle": None,
            "is_filtered": False,
        }
        empty_payload = {"rows": [], "total_row_count": 565}
        final_payload = {
            "rows": [
                {
                    "row_index": 204,
                    "selected": False,
                    "fields": [{"role": "AXStaticText", "text": "前 250 行家长"}],
                }
            ],
            "total_row_count": 565,
        }
        config = {"application_names": ["WeCom"], "conversation_navigation": {}}
        with (
            patch.object(
                drafting,
                "draft_operation_settings",
                return_value={"draftInsertionEnabled": True},
            ),
            patch.object(drafting, "get_conversation_state", return_value=target),
            patch.object(drafting.WeComControlLease, "acquire", return_value=FakeLease()),
            patch.object(
                drafting,
                "read_conversation_rows",
                side_effect=[empty_payload, empty_payload, final_payload],
            ) as read,
            patch.object(drafting, "select_existing_conversation") as select,
            patch.object(
                drafting,
                "_fill_current_composer_when_ready",
                return_value={"draft_length": 4},
            ) as fill,
            patch.object(drafting.time, "sleep"),
        ):
            result = drafting.fill_conversation_draft("ax-unsafe", "测试草稿", config=config)

        self.assertEqual(
            [
                ((["WeCom"],), {"visible_only": False, "max_rows": 50}),
                ((["WeCom"],), {"visible_only": False, "max_rows": 150}),
                ((["WeCom"],), {"visible_only": False, "max_rows": 250}),
            ],
            read.call_args_list,
        )
        select.assert_called_once_with(
            204, ["WeCom"], expected_title="前 250 行家长", expected_subtitle=None
        )
        fill.assert_called_once_with("测试草稿", "前 250 行家长", ["WeCom"])
        self.assertFalse(result["messageSent"])

    def test_ambiguous_title_can_use_explicit_current_selection(self):
        target = {
            "id": "archived-target",
            "title": "同名家长",
            "subtitle": "旧预览",
            "is_filtered": False,
        }
        config = {
            "application_names": ["WeCom"],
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
            patch.object(
                drafting,
                "read_conversation_rows",
                return_value={
                    "rows": [
                        {
                            "row_index": 3,
                            "selected": True,
                            "fields": [{"role": "AXStaticText", "text": "同名家长"}],
                        }
                    ],
                    "total_row_count": 1,
                },
            ) as read,
            patch.object(drafting, "select_existing_conversation") as select,
            patch.object(
                drafting,
                "_fill_current_composer_when_ready",
                return_value={"draft_length": 4},
            ) as fill,
            patch.object(drafting.time, "sleep"),
        ):
            result = drafting.fill_conversation_draft(
                "archived-target",
                "测试草稿",
                config=config,
                use_current_selection=True,
            )

        select.assert_not_called()
        read.assert_called_once_with(["WeCom"], visible_only=True)
        fill.assert_called_once_with("测试草稿", "同名家长", ["WeCom"])
        self.assertFalse(result["targetVerified"])
        self.assertTrue(result["teacherVerificationRequired"])

    def test_current_selection_fallback_rejects_wrong_or_unselected_title(self):
        candidates = [
            {"title": "同名家长", "selected": False},
            {"title": "其他会话", "selected": True},
        ]

        with self.assertRaisesRegex(drafting.DraftOperationError, "手动打开") as raised:
            drafting._resolve_current_selection(candidates, {"title": "同名家长"})

        self.assertEqual("current_conversation_not_target", raised.exception.code)

    def test_batch_match_expands_only_until_all_targets_are_found(self):
        target = {"id": "ax-safe", "title": "稍早家长", "subtitle": None}
        empty_payload = {"rows": [], "total_row_count": 565}
        found_payload = {
            "rows": [
                {
                    "row_index": 104,
                    "selected": False,
                    "fields": [{"role": "AXStaticText", "text": "稍早家长"}],
                }
            ],
            "total_row_count": 565,
        }
        config = {"application_names": ["WeCom"], "source_profile": {"id": "test-profile"}}
        with (
            patch.object(drafting.WeComControlLease, "acquire", return_value=FakeLease()),
            patch.object(
                drafting,
                "read_conversation_rows",
                side_effect=[empty_payload, found_payload],
            ) as read,
            patch.object(drafting, "get_conversation_state", return_value=target),
        ):
            result = drafting.match_recent_conversations(
                ["ax-safe"], config=config, expand_as_needed=True
            )

        self.assertEqual("extended", result["scope"])
        self.assertEqual(104, result["matches"][0]["rowIndex"])
        self.assertEqual([50, 150], [call.kwargs["max_rows"] for call in read.call_args_list])


if __name__ == "__main__":
    unittest.main()
