import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from subprocess import CompletedProcess
from unittest.mock import patch

from wecomcatch import cli


class FakeControlLease:
    descriptor = 91

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return None


class CliSyncTest(unittest.TestCase):
    def test_doctor_reports_process_probe_failure(self):
        process_result = CompletedProcess(
            args=["pgrep"],
            returncode=3,
            stdout="",
            stderr="process inspection unavailable",
        )
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(cli, "DIAGNOSTICS_DIR", Path(directory)),
            patch.object(cli, "ensure_layout"),
            patch.object(
                cli,
                "load_config",
                return_value={
                    "application_names": ["WeCom"],
                    "accessibility_max_depth": 1,
                    "accessibility_max_children": 10,
                },
            ),
            patch.object(cli.subprocess, "run", return_value=process_result),
            patch.object(
                cli,
                "inspect",
                return_value=(
                    "tree.json",
                    {
                        "trusted": True,
                        "application": "WeCom",
                    },
                ),
            ),
        ):
            output = StringIO()
            with redirect_stdout(output):
                result = cli.command_doctor()

        self.assertEqual(0, result)
        self.assertIn('"process_probe_error": "process inspection unavailable"', output.getvalue())

    def test_full_sidebar_scan_aggregates_then_persists_once(self):
        candidate = {
            "id": "ax-sidebar",
            "title": "Sidebar Chat",
            "identity_hint": "sidebar\\0one",
            "row_index": 1,
            "archive_filter": {"excluded": False},
        }
        config = {"application_names": ["WeCom"]}
        snapshot = (
            "snapshot.json",
            {
                "rows": [{"row_index": 1}],
                "rounds": 5,
                "total_row_count": 1,
                "window_size": {"width": 1200, "height": 800},
                "conversation_table_width": 250,
                "previous_scroll_value": 0.35,
                "settle_ms": 80,
                "overlap_rows": 2,
            },
        )
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(cli, "DIAGNOSTICS_DIR", Path(directory)),
            patch.object(cli, "initialize"),
            patch.object(cli, "inspect_conversation_scan", return_value=snapshot) as inspect,
            patch.object(cli, "conversation_candidates_from_rows", return_value=[candidate]),
            patch.object(cli, "annotate_candidates", return_value=[candidate]),
            patch.object(cli, "record_scan", return_value={"new_registration_ids": []}) as record,
            patch.object(cli, "_persist_scan_metadata"),
            patch.object(
                cli,
                "scan_recommendation",
                return_value={"recommended_mode": "quick", "reasons": []},
            ),
            patch.object(
                cli,
                "scan_coverage",
                return_value={
                    "registry_total": 1,
                    "observed_this_scan": 1,
                    "missing_from_registry": 0,
                    "filtered_count": 0,
                },
            ),
        ):
            result = cli._run_full_sidebar_scan(config)

        inspect.assert_called_once_with(["WeCom"], settle_seconds=0.08, overlap_rows=2)
        self.assertEqual(5, result["rounds"])
        self.assertEqual(1, result["observed_count"])
        self.assertEqual(1, result["raw_row_count"])
        self.assertEqual(1, result["source_total_row_count"])
        self.assertEqual("single_process_visible_rows_v1", result["scan_engine"])
        record.assert_called_once()
        self.assertEqual([candidate], record.call_args.args[0])

    def test_full_sidebar_scan_rejects_incomplete_coverage_before_persisting(self):
        config = {"application_names": ["WeCom"]}
        snapshot = (
            "snapshot.json",
            {
                "rows": [{"row_index": 1}],
                "total_row_count": 100,
                "scroll_value": 0.0,
                "previous_scroll_value": 0.5,
            },
        )
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(cli, "DIAGNOSTICS_DIR", Path(directory)),
            patch.object(cli, "initialize"),
            patch.object(cli, "inspect_conversation_scan", return_value=snapshot),
            patch.object(cli, "record_scan") as record,
            patch.object(cli, "record_sidebar_scan"),
            patch.object(cli, "restore_wecom_window"),
        ):
            with self.assertRaisesRegex(RuntimeError, "scan incomplete"):
                cli._run_full_sidebar_scan(config)

        record.assert_not_called()

    def test_full_sidebar_scan_rejects_native_coverage_failure_before_persisting(self):
        config = {"application_names": ["WeCom"]}
        snapshot = (
            "snapshot.json",
            {
                "rows": [{"row_index": index} for index in range(80)],
                "total_row_count": 100,
                "coverage_complete": False,
            },
        )
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(cli, "DIAGNOSTICS_DIR", Path(directory)),
            patch.object(cli, "initialize"),
            patch.object(cli, "inspect_conversation_scan", return_value=snapshot),
            patch.object(cli, "record_scan") as record,
            patch.object(cli, "record_sidebar_scan"),
            patch.object(cli, "restore_wecom_window"),
        ):
            with self.assertRaisesRegex(RuntimeError, "observed 80 of 100 rows"):
                cli._run_full_sidebar_scan(config)

        record.assert_not_called()

    def test_full_sidebar_scan_accepts_ninety_percent_coverage_as_baseline(self):
        config = {"application_names": ["WeCom"]}
        candidate_rows = [{"row_index": index} for index in range(90)]
        snapshot = (
            "snapshot.json",
            {
                "rows": candidate_rows,
                "total_row_count": 100,
                "coverage_complete": False,
            },
        )
        candidates = [
            {
                "id": f"ax-{index}",
                "title": f"Chat {index}",
                "identity_hint": f"chat-{index}",
                "row_index": index,
                "archive_filter": {"excluded": False},
            }
            for index in range(90)
        ]
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(cli, "DIAGNOSTICS_DIR", Path(directory)),
            patch.object(cli, "initialize"),
            patch.object(cli, "inspect_conversation_scan", return_value=snapshot),
            patch.object(cli, "conversation_candidates_from_rows", return_value=candidates),
            patch.object(cli, "annotate_candidates", return_value=candidates),
            patch.object(cli, "record_scan", return_value={"new_registration_ids": []}) as record,
            patch.object(cli, "scan_coverage", return_value={
                "registry_total": 90,
                "observed_this_scan": 90,
                "missing_from_registry": 0,
                "filtered_count": 0,
            }),
            patch.object(cli, "scan_recommendation", return_value={"reasons": []}),
        ):
            result = cli._run_full_sidebar_scan(config)

        self.assertTrue(result["coverage_complete"])
        self.assertAlmostEqual(0.9, result["coverage_ratio"])
        self.assertEqual("full_coverage_threshold", result["stop_reason"])
        record.assert_called_once()

    def test_full_sidebar_scan_rejects_window_resize_before_persisting(self):
        config = {"application_names": ["WeCom"]}
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(cli, "DIAGNOSTICS_DIR", Path(directory)),
            patch.object(cli, "initialize"),
            patch.object(
                cli,
                "inspect_conversation_scan",
                side_effect=RuntimeError("WeCom window size changed during full sidebar scan"),
            ),
            patch.object(cli, "record_scan") as record,
            patch.object(cli, "record_sidebar_scan"),
            patch.object(
                cli,
                "normalize_wecom_window",
                return_value={
                    "changed": True,
                },
            ) as normalize_window,
            patch.object(cli, "restore_wecom_window") as restore_window,
        ):
            with self.assertRaisesRegex(RuntimeError, "window size changed"):
                cli._run_full_sidebar_scan(config)

        record.assert_not_called()
        normalize_window.assert_called_once_with(config)
        restore_window.assert_called_once_with({"changed": True}, config)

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
        with (
            patch.object(cli, "archive_job_status", return_value={"job_status": "exited"}),
            patch.object(cli.WeComControlLease, "acquire", return_value=FakeControlLease()),
            patch.object(cli, "load_config", return_value={"application_names": ["WeCom"]}),
            patch.object(cli, "_run_full_sidebar_scan", return_value=scan_result) as full_scan,
            patch.object(cli, "detect_and_mark_stale", return_value=changes) as detect,
            patch.object(cli, "unstarted_target_ids", return_value=[]),
            patch.object(
                cli,
                "pending_conversations",
                return_value=[
                    {"id": "new-chat"},
                    {"id": "changed-chat"},
                    {"id": "retry-chat"},
                    {"id": "missing-chat"},
                ],
            ),
            patch.object(
                cli, "start_archive_pending_job", return_value={"job_status": "running"}
            ) as start,
        ):
            with redirect_stdout(StringIO()):
                result = cli.command_sync_start()

        self.assertEqual(0, result)
        full_scan.assert_called_once()
        detect.assert_called_once_with("full-sidebar-test")
        start.assert_called_once_with(
            conversation_ids=["new-chat", "changed-chat", "retry-chat"],
            mode="sync",
            control_lock_fd=91,
        )

    def test_sync_start_drains_unstarted_generation_before_new_pending_rows(self):
        scan_result = {
            "scan_id": "full-sidebar-resume",
            "observed_ids": ["unstarted-a", "unstarted-b", "new-history"],
            "new_registration_ids": ["new-history"],
        }
        with (
            patch.object(cli, "archive_job_status", return_value={"job_status": "exited"}),
            patch.object(cli.WeComControlLease, "acquire", return_value=FakeControlLease()),
            patch.object(cli, "load_config", return_value={"application_names": ["WeCom"]}),
            patch.object(cli, "_run_full_sidebar_scan", return_value=scan_result),
            patch.object(
                cli,
                "detect_and_mark_stale",
                return_value={
                    "marked_count": 0,
                    "stale_conversations": [],
                },
            ),
            patch.object(
                cli,
                "unstarted_target_ids",
                return_value=[
                    "unstarted-a",
                    "unstarted-b",
                ],
            ),
            patch.object(
                cli,
                "pending_conversations",
                return_value=[
                    {"id": "unstarted-a"},
                    {"id": "unstarted-b"},
                    {"id": "new-history"},
                ],
            ),
            patch.object(
                cli,
                "start_archive_pending_job",
                return_value={
                    "job_status": "running",
                },
            ) as start,
        ):
            output = StringIO()
            with redirect_stdout(output):
                result = cli.command_sync_start()

        self.assertEqual(0, result)
        start.assert_called_once_with(
            conversation_ids=["unstarted-a", "unstarted-b"],
            mode="sync",
            control_lock_fd=91,
        )
        self.assertIn('"resume_unstarted_count": 2', output.getvalue())
        self.assertIn('"deferred_pending_count": 1', output.getvalue())

    def test_sync_start_does_not_scan_while_job_is_running(self):
        with (
            patch.object(cli, "archive_job_status", return_value={"job_status": "running"}),
            patch.object(cli, "_run_full_sidebar_scan") as full_scan,
        ):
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
        with (
            patch.object(cli, "archive_job_status", return_value={"job_status": "exited"}),
            patch.object(cli.WeComControlLease, "acquire", return_value=FakeControlLease()),
            patch.object(cli, "load_config", return_value={"application_names": ["WeCom"]}),
            patch.object(cli, "_run_full_sidebar_scan", return_value=scan_result),
            patch.object(
                cli,
                "detect_and_mark_stale",
                return_value={
                    "marked_count": 0,
                    "stale_conversations": [],
                },
            ),
            patch.object(cli, "unstarted_target_ids", return_value=[]),
            patch.object(cli, "pending_conversations", return_value=[]),
            patch.object(cli, "start_archive_pending_job") as start,
        ):
            output = StringIO()
            with redirect_stdout(output):
                result = cli.command_sync_start()

        self.assertEqual(0, result)
        start.assert_not_called()
        self.assertIn("no_new_or_changed_conversations", output.getvalue())


if __name__ == "__main__":
    unittest.main()
