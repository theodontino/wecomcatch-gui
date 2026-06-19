import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import call, patch

from wecomcatch import cli


class CliSyncTest(unittest.TestCase):
    def test_full_sidebar_scan_only_stabilizes_near_bottom(self):
        candidate = {
            "id": "ax-sidebar",
            "title": "Sidebar Chat",
            "identity_hint": "sidebar\\0one",
            "row_index": 1,
            "archive_filter": {"excluded": False},
        }
        config = {"application_names": ["WeCom"]}
        with tempfile.TemporaryDirectory() as directory, \
             patch.object(cli, "DIAGNOSTICS_DIR", Path(directory)), \
             patch.object(cli, "initialize"), \
             patch.object(cli, "inspect_conversations", return_value=("snapshot.json", {})) as inspect, \
             patch.object(cli, "conversation_candidates_from_rows", return_value=[candidate]), \
             patch.object(cli, "annotate_candidates", return_value=[candidate]), \
             patch.object(cli, "record_scan", return_value={"new_registration_ids": []}), \
             patch.object(cli, "scan_coverage", return_value={
                 "registry_total": 1,
                 "observed_this_scan": 1,
                 "missing_from_registry": 0,
                 "filtered_count": 0,
             }), \
             patch.object(cli, "get_conversation_scroll",
                          side_effect=[0.35, 0.0, 0.2, 0.4, 0.6, 0.99, 0.99, 0.99]), \
             patch.object(cli, "scroll_conversation_list") as scroll, \
             patch.object(cli.time, "sleep"):
            result = cli._run_full_sidebar_scan(config)

        self.assertEqual(7, inspect.call_count)
        self.assertEqual(1, result["observed_count"])
        self.assertEqual(call(0.0, ["WeCom"]), scroll.call_args_list[0])
        self.assertEqual(call(0.35, ["WeCom"]), scroll.call_args_list[-1])

    def test_sync_start_full_scans_then_archives_only_selected_targets(self):
        scan_result = {
            "scan_id": "full-sidebar-test",
            "observed_ids": ["new-chat", "changed-chat", "retry-chat"],
            "new_registration_ids": ["new-chat"],
            "new_registration_count": 1,
            "rounds": 10,
            "observed_count": 3,
            "registry_total": 3,
            "missing_from_registry": 0,
            "filtered_count": 0,
            "report_path": "scan.json",
        }
        changes = {
            "marked_count": 1,
            "stale_conversations": [{"id": "changed-chat"}],
        }
        with patch.object(cli, "archive_job_status", return_value={"job_status": "exited"}), \
             patch.object(cli, "load_config", return_value={"application_names": ["WeCom"]}), \
             patch.object(cli, "_run_full_sidebar_scan", return_value=scan_result) as full_scan, \
             patch.object(cli, "detect_and_mark_stale", return_value=changes) as detect, \
             patch.object(cli, "unfinished_target_ids", return_value=["retry-chat", "missing-chat"]), \
             patch.object(cli, "start_archive_pending_job", return_value={"job_status": "running"}) as start:
            with redirect_stdout(StringIO()):
                result = cli.command_sync_start()

        self.assertEqual(0, result)
        full_scan.assert_called_once()
        detect.assert_called_once_with("full-sidebar-test")
        start.assert_called_once_with(
            conversation_ids=["new-chat", "changed-chat", "retry-chat"],
            mode="sync",
        )

    def test_sync_start_does_not_scan_while_job_is_running(self):
        with patch.object(cli, "archive_job_status", return_value={"job_status": "running"}), \
             patch.object(cli, "_run_full_sidebar_scan") as full_scan:
            with redirect_stdout(StringIO()):
                result = cli.command_sync_start()

        self.assertEqual(0, result)
        full_scan.assert_not_called()

    def test_sync_start_does_not_launch_when_full_scan_has_no_changes(self):
        scan_result = {
            "scan_id": "full-sidebar-test",
            "observed_ids": ["same-chat"],
            "new_registration_ids": [],
            "new_registration_count": 0,
            "rounds": 10,
            "observed_count": 1,
            "registry_total": 1,
            "missing_from_registry": 0,
            "filtered_count": 0,
            "report_path": "scan.json",
        }
        with patch.object(cli, "archive_job_status", return_value={"job_status": "exited"}), \
             patch.object(cli, "load_config", return_value={"application_names": ["WeCom"]}), \
             patch.object(cli, "_run_full_sidebar_scan", return_value=scan_result), \
             patch.object(cli, "detect_and_mark_stale", return_value={
                 "marked_count": 0, "stale_conversations": [],
             }), \
             patch.object(cli, "unfinished_target_ids", return_value=[]), \
             patch.object(cli, "start_archive_pending_job") as start:
            output = StringIO()
            with redirect_stdout(output):
                result = cli.command_sync_start()

        self.assertEqual(0, result)
        start.assert_not_called()
        self.assertIn("no_new_or_changed_conversations", output.getvalue())


if __name__ == "__main__":
    unittest.main()
