import unittest
from contextlib import redirect_stdout
from io import StringIO
from unittest.mock import call, patch

from wecomcatch import cli


class CliScanTest(unittest.TestCase):
    def test_full_sidebar_scan_only_stabilizes_near_bottom(self):
        candidate = {
            "id": "ax-sidebar",
            "title": "Sidebar Chat",
            "identity_hint": "sidebar\\0one",
            "row_index": 1,
            "archive_filter": {"excluded": False},
        }
        with patch.object(cli, "initialize"), \
             patch.object(cli, "load_config", return_value={"application_names": ["WeCom"]}), \
             patch.object(cli, "inspect_conversations", return_value=("snapshot.json", {})) as inspect, \
             patch.object(cli, "conversation_candidates_from_rows", return_value=[candidate]), \
             patch.object(cli, "annotate_candidates", return_value=[candidate]), \
             patch.object(cli, "record_scan"), \
             patch.object(cli, "scan_coverage", return_value={
                 "registry_total": 1,
                 "observed_this_scan": 1,
                 "missing_from_registry": 0,
                 "filtered_count": 0,
             }), \
             patch("wecomcatch.navigation.get_conversation_scroll",
                   side_effect=[0.35, 0.0, 0.2, 0.4, 0.6, 0.99, 0.99, 0.99]), \
             patch("wecomcatch.navigation.scroll_conversation_list") as scroll, \
             patch("time.sleep"):
            with redirect_stdout(StringIO()):
                result = cli.command_scan_full_sidebar()

        self.assertEqual(0, result)
        self.assertEqual(7, inspect.call_count)
        self.assertEqual(call(0.0, ["WeCom"]), scroll.call_args_list[0])
        self.assertEqual(call(0.35, ["WeCom"]), scroll.call_args_list[-1])

    def test_incremental_auto_archives_only_new_and_changed_conversations(self):
        scan_result = {
            "candidates": [{"id": "new-chat"}],
            "scan": {
                "scan_id": "scan-test",
                "new_registrations": 1,
                "new_registration_ids": ["new-chat"],
            },
            "coverage": {
                "observed_this_scan": 1,
                "registry_total": 3,
                "missing_from_registry": 2,
                "filtered_count": 0,
            },
        }
        stale_report = {
            "marked_count": 1,
            "stale_conversations": [{"id": "changed-chat"}],
        }
        archive_report = {"status": "complete", "task_count": 2, "tasks": []}
        config = {"application_names": ["WeCom"]}
        with patch.object(cli, "load_config", return_value=config), \
             patch.object(cli, "_run_session_scan", return_value=scan_result), \
             patch.object(cli, "detect_and_mark_stale", return_value=stale_report), \
             patch.object(cli, "archive_pending", return_value=archive_report) as archive:
            with redirect_stdout(StringIO()):
                result = cli.command_check_incremental(auto_mode=True)

        self.assertEqual(0, result)
        archive.assert_called_once_with(
            0,
            config,
            conversation_ids=["new-chat", "changed-chat"],
        )


if __name__ == "__main__":
    unittest.main()
