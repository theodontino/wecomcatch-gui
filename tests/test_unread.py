import tempfile
import unittest
from pathlib import Path
from subprocess import CompletedProcess
from unittest.mock import patch

from wecomcatch import drafting, gui_database, unread


class RestoreUnreadAuthorizationTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path_patch = patch.object(
            gui_database, "GUI_DATABASE_PATH", Path(self.temp.name) / "gui.sqlite3"
        )
        self.path_patch.start()

    def tearDown(self):
        self.path_patch.stop()
        self.temp.cleanup()

    def test_restore_unread_has_independent_one_time_authorization(self):
        with self.assertRaises(unread.RestoreUnreadError) as raised:
            unread.save_unread_operation_settings(True)
        self.assertEqual("restore_unread_authorization_required", raised.exception.code)

        enabled = unread.save_unread_operation_settings(True, acknowledge=True)
        self.assertTrue(enabled["restoreUnreadEnabled"])
        self.assertEqual("restore-unread-v1", enabled["restoreUnreadAuthorizationVersion"])

        unread.save_unread_operation_settings(False)
        self.assertTrue(unread.save_unread_operation_settings(True)["restoreUnreadEnabled"])

    def test_draft_and_unread_settings_do_not_overwrite_each_other(self):
        drafting.save_draft_operation_settings(True, acknowledge=True)
        unread.save_unread_operation_settings(True, acknowledge=True)
        drafting.save_draft_operation_settings(False)

        self.assertTrue(unread.unread_operation_settings()["restoreUnreadEnabled"])
        unread.save_unread_operation_settings(False)
        self.assertFalse(drafting.draft_operation_settings()["draftInsertionEnabled"])
        self.assertEqual(
            "draft-fill-v1",
            drafting.draft_operation_settings()["draftAuthorizationVersion"],
        )

    def test_environment_flag_cannot_bypass_persisted_authorization(self):
        with patch.dict("os.environ", {unread.RESTORE_UNREAD_ENV: "1"}, clear=False):
            self.assertFalse(unread.restore_unread_requested())
            unread.save_unread_operation_settings(True, acknowledge=True)
            self.assertTrue(unread.restore_unread_requested())

    def test_optional_setting_failure_does_not_block_archive_start(self):
        with (
            patch.dict("os.environ", {unread.RESTORE_UNREAD_ENV: "1"}, clear=False),
            patch.object(
                unread, "unread_operation_settings", side_effect=RuntimeError("synthetic")
            ),
        ):
            self.assertFalse(unread.restore_unread_requested())


class RestoreUnreadNativeBridgeTest(unittest.TestCase):
    def test_helper_requires_verified_identity_and_no_communication_result(self):
        completed = CompletedProcess(
            args=[],
            returncode=0,
            stdout=(
                '{"ok":true,"restored":true,"already_unread":false,"communication_action":false}'
            ),
            stderr="",
        )
        with (
            patch.object(unread, "build_navigation_tool", return_value=Path("/tmp/axnavigate")),
            patch.object(unread.subprocess, "run", return_value=completed) as run,
        ):
            result = unread.restore_conversation_unread(
                7,
                ["WCGFakeWeCom"],
                expected_title="虚构会话",
                expected_subtitle="虚构预览",
            )

        self.assertTrue(result["restored"])
        self.assertEqual(
            [
                "/tmp/axnavigate",
                "--restore-conversation-unread",
                "--conversation-row",
                "7",
                "--expected-title",
                "虚构会话",
                "--expected-subtitle",
                "虚构预览",
                "WCGFakeWeCom",
            ],
            run.call_args.args[0],
        )

    def test_helper_rejects_missing_no_communication_attestation(self):
        completed = CompletedProcess(
            args=[],
            returncode=0,
            stdout='{"ok":true,"restored":true}',
            stderr="",
        )
        with (
            patch.object(unread, "build_navigation_tool", return_value=Path("/tmp/axnavigate")),
            patch.object(unread.subprocess, "run", return_value=completed),
        ):
            with self.assertRaises(unread.RestoreUnreadError) as raised:
                unread.restore_conversation_unread(1, ["WCGFakeWeCom"], expected_title="虚构会话")

        self.assertEqual("restore_unread_boundary_violation", raised.exception.code)

    def test_helper_failure_exposes_only_safe_error_code(self):
        completed = CompletedProcess(
            args=[],
            returncode=2,
            stdout=(
                '{"ok":false,"code":"restore_unread_action_unavailable",'
                '"error":"private AX tree details"}'
            ),
            stderr="private stderr",
        )
        with (
            patch.object(unread, "build_navigation_tool", return_value=Path("/tmp/axnavigate")),
            patch.object(unread.subprocess, "run", return_value=completed),
        ):
            with self.assertRaises(unread.RestoreUnreadError) as raised:
                unread.restore_conversation_unread(1, ["WCGFakeWeCom"], expected_title="虚构会话")

        self.assertEqual("restore_unread_action_unavailable", raised.exception.code)
        self.assertEqual("企微未读状态恢复失败", str(raised.exception))


if __name__ == "__main__":
    unittest.main()
