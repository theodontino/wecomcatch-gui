import signal
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from wecomcatch import jobs


class JobMonitorTest(unittest.TestCase):
    def test_start_reuses_existing_running_job(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(jobs, "JOBS_DIR", Path(directory)),
            patch.object(jobs, "ACTIVE_JOB_PATH", Path(directory) / "active.json"),
            patch.object(jobs, "_pid_running", return_value=True),
            patch.object(
                jobs, "archive_job_status", return_value={"job_status": "running"}
            ) as status,
            patch.object(jobs.subprocess, "Popen") as popen,
        ):
            jobs._write_json(jobs.ACTIVE_JOB_PATH, {"job_id": "old", "pid": 123})

            result = jobs.start_archive_pending_job(0)

        self.assertTrue(result["already_running"])
        status.assert_called_once()
        popen.assert_not_called()

    def test_status_recommends_export_after_complete_batch(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(jobs, "JOBS_DIR", Path(directory) / "jobs"),
            patch.object(jobs, "RUNS_DIR", Path(directory) / "runs"),
            patch.object(jobs, "ACTIVE_JOB_PATH", Path(directory) / "jobs" / "active.json"),
            patch.object(jobs, "_pid_running", return_value=False),
            patch.object(
                jobs,
                "database_status",
                return_value={"conversations": {"complete": 2}, "messages": 5, "recent_runs": []},
            ),
            patch.object(
                jobs,
                "load_config",
                return_value={
                    "job_monitor": {"poll_seconds": 600, "default_seconds_per_conversation": 120}
                },
            ),
        ):
            jobs.RUNS_DIR.mkdir(parents=True)
            report = {
                "status": "complete",
                "task_count": 2,
                "tasks": [
                    {"status": "complete"},
                    {"status": "client_limit"},
                ],
                "ignored": [],
            }
            report_path = jobs.RUNS_DIR / "batch-20260616-000000.json"
            jobs._write_json(report_path, report)
            meta = {
                "job_id": "job",
                "pid": 999,
                "started_at": "2026-06-16T00:00:00+00:00",
                "report_path": str(report_path),
            }

            result = jobs.archive_job_status(meta)

        self.assertEqual("exited", result["job_status"])
        self.assertEqual("run_export_next", result["decision"])
        self.assertEqual(2, result["batch"]["completed"])

    def test_status_recommends_next_archive_when_pending_remains(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(jobs, "JOBS_DIR", Path(directory) / "jobs"),
            patch.object(jobs, "RUNS_DIR", Path(directory) / "runs"),
            patch.object(jobs, "ACTIVE_JOB_PATH", Path(directory) / "jobs" / "active.json"),
            patch.object(jobs, "_pid_running", return_value=False),
            patch.object(
                jobs,
                "database_status",
                return_value={
                    "conversations": {"complete": 2, "pending": 3},
                    "messages": 5,
                    "recent_runs": [],
                },
            ),
            patch.object(
                jobs,
                "load_config",
                return_value={
                    "job_monitor": {"poll_seconds": 600, "default_seconds_per_conversation": 120}
                },
            ),
        ):
            jobs.RUNS_DIR.mkdir(parents=True)
            report = {
                "status": "complete",
                "task_count": 2,
                "tasks": [
                    {"status": "complete"},
                    {"status": "complete"},
                ],
                "ignored": [],
            }
            report_path = jobs.RUNS_DIR / "batch-20260616-000000.json"
            jobs._write_json(report_path, report)
            meta = {
                "job_id": "job",
                "pid": 999,
                "started_at": "2026-06-16T00:00:00+00:00",
                "report_path": str(report_path),
            }

            result = jobs.archive_job_status(meta)

        self.assertEqual("start_next_archive_pending", result["decision"])
        self.assertEqual(3, result["estimate"]["remaining_conversations"])

    def test_targeted_sync_completion_ignores_unrelated_pending_rows(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(jobs, "JOBS_DIR", Path(directory) / "jobs"),
            patch.object(jobs, "RUNS_DIR", Path(directory) / "runs"),
            patch.object(jobs, "ACTIVE_JOB_PATH", Path(directory) / "jobs" / "active.json"),
            patch.object(jobs, "_pid_running", return_value=False),
            patch.object(
                jobs,
                "database_status",
                return_value={
                    "conversations": {"complete": 2, "pending": 99},
                    "messages": 5,
                    "recent_runs": [],
                },
            ),
            patch.object(jobs, "load_config", return_value={"job_monitor": {}}),
        ):
            jobs.RUNS_DIR.mkdir(parents=True)
            report_path = jobs.RUNS_DIR / "batch-sync.json"
            jobs._write_json(
                report_path,
                {
                    "status": "complete",
                    "task_count": 1,
                    "tasks": [{"conversation_id": "changed", "status": "complete"}],
                },
            )
            result = jobs.archive_job_status(
                {
                    "job_id": "sync",
                    "mode": "sync",
                    "pid": 999,
                    "target_count": 1,
                    "started_at": "2026-06-16T00:00:00+00:00",
                    "report_path": str(report_path),
                }
            )

        self.assertEqual("run_export_next", result["decision"])

    def test_status_flags_incomplete_batch_after_process_exit(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(jobs, "JOBS_DIR", Path(directory) / "jobs"),
            patch.object(jobs, "RUNS_DIR", Path(directory) / "runs"),
            patch.object(jobs, "ACTIVE_JOB_PATH", Path(directory) / "jobs" / "active.json"),
            patch.object(jobs, "_pid_running", return_value=False),
            patch.object(
                jobs,
                "database_status",
                return_value={"conversations": {"pending": 1}, "messages": 5, "recent_runs": []},
            ),
            patch.object(
                jobs,
                "load_config",
                return_value={
                    "job_monitor": {"poll_seconds": 600, "default_seconds_per_conversation": 120}
                },
            ),
        ):
            jobs.RUNS_DIR.mkdir(parents=True)
            report = {
                "status": "running",
                "task_count": 2,
                "tasks": [
                    {"status": "complete", "conversation_id": "done", "row_index": 1},
                    {"status": "running", "conversation_id": "stuck", "row_index": 2},
                ],
                "ignored": [],
            }
            report_path = jobs.RUNS_DIR / "batch-20260616-000000.json"
            jobs._write_json(report_path, report)
            meta = {
                "job_id": "job",
                "pid": 999,
                "started_at": "2026-06-16T00:00:00+00:00",
                "report_path": str(report_path),
            }

            result = jobs.archive_job_status(meta)

        self.assertEqual("review_incomplete_batch_before_restart", result["decision"])
        self.assertEqual(1, result["batch"]["running"])
        self.assertEqual("stuck", result["batch"]["running_tasks"][0]["conversation_id"])

    def test_start_creates_background_process_metadata(self):
        process = Mock(pid=456)
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(jobs, "JOBS_DIR", Path(directory) / "jobs"),
            patch.object(jobs, "ACTIVE_JOB_PATH", Path(directory) / "jobs" / "active.json"),
            patch.object(jobs, "_pid_running", return_value=False),
            patch.object(jobs.subprocess, "Popen", return_value=process),
            patch.object(jobs, "update_inherited_lease_owner") as update_owner,
            patch.object(jobs, "archive_job_status", return_value={"job_status": "running"}),
        ):
            result = jobs.start_archive_pending_job(
                0,
                conversation_ids=["ax-a", "ax-b"],
                mode="sync",
                control_lock_fd=91,
            )
            meta = jobs._read_json(jobs.ACTIVE_JOB_PATH)
            target_payload = jobs._read_json(Path(meta["target_file"]))

        self.assertTrue(result["started"])
        self.assertEqual(456, meta["pid"])
        self.assertEqual(0, meta["limit"])
        self.assertEqual(2, meta["target_count"])
        self.assertEqual("sync", meta["mode"])
        self.assertEqual(["ax-a", "ax-b"], target_payload["conversation_ids"])
        update_owner.assert_called_once_with(91, 456, jobs.PROJECT_ROOT.name)

    def test_unfinished_target_ids_excludes_completed_tasks(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(jobs, "JOBS_DIR", Path(directory) / "jobs"),
            patch.object(jobs, "RUNS_DIR", Path(directory) / "runs"),
            patch.object(jobs, "ACTIVE_JOB_PATH", Path(directory) / "jobs" / "active.json"),
        ):
            jobs.JOBS_DIR.mkdir(parents=True)
            jobs.RUNS_DIR.mkdir(parents=True)
            target_path = jobs.JOBS_DIR / "sync-targets.json"
            report_path = jobs.RUNS_DIR / "batch-test.json"
            jobs._write_json(target_path, {"conversation_ids": ["done", "failed", "unstarted"]})
            jobs._write_json(
                report_path,
                {
                    "status": "partial",
                    "task_count": 3,
                    "tasks": [
                        {"conversation_id": "done", "status": "complete"},
                        {"conversation_id": "failed", "status": "failed"},
                    ],
                },
            )
            meta = {
                "mode": "sync",
                "target_file": str(target_path),
                "report_path": str(report_path),
            }

            result = jobs.unfinished_target_ids(meta)
            unstarted = jobs.unstarted_target_ids(meta)

        self.assertEqual(["failed", "unstarted"], result)
        self.assertEqual(["unstarted"], unstarted)

    def test_stop_archive_job_signals_only_the_exact_active_process_group(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(jobs, "ACTIVE_JOB_PATH", Path(directory) / "active.json"),
            patch.object(jobs, "_pid_running", return_value=True),
            patch.object(
                jobs,
                "archive_job_status",
                return_value={"job_id": "archive-synthetic", "job_status": "running"},
            ),
            patch.object(jobs.os, "killpg") as killpg,
        ):
            jobs._write_json(
                jobs.ACTIVE_JOB_PATH,
                {"job_id": "archive-synthetic", "pid": 8765},
            )

            result = jobs.stop_archive_job("archive-synthetic")

        self.assertTrue(result["stop_requested"])
        killpg.assert_called_once_with(8765, signal.SIGINT)


if __name__ == "__main__":
    unittest.main()
