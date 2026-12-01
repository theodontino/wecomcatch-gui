import json
import signal
import sqlite3
import subprocess
import tempfile
import threading
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from wecomcatch.gui_tasks import GuiTaskManager


class GuiSummaryTaskTest(unittest.TestCase):
    def test_summary_batch_continues_after_one_conversation_fails(self):
        manager = GuiTaskManager()

        def summarize(conversation_id, *_args, **_kwargs):
            if conversation_id == "chat-fail":
                raise RuntimeError("model request failed")
            return {
                "status": "summarized",
                "remainingMessageCount": 0,
                "summary": {"id": f"summary-{conversation_id}"},
            }

        with (
            patch(
                "wecomcatch.summary_service.summarize_incremental_conversation",
                side_effect=summarize,
            ),
            patch("wecomcatch.gui_database.commit_summary_build") as commit_build,
            patch("wecomcatch.gui_database.discard_summary_build") as discard_build,
        ):
            task = manager.start_summary_task(["chat-ok", "chat-fail"], {"model": "test"}, True)
            deadline = time.monotonic() + 2
            while time.monotonic() < deadline:
                current = next(item for item in manager.snapshot() if item["id"] == task["id"])
                if current["status"] != "running":
                    break
                time.sleep(0.01)

        self.assertEqual("partial", current["status"])
        self.assertEqual(1, current["completedCount"])
        self.assertEqual(1, current["failedCount"])
        self.assertEqual("chat-fail", current["failures"][0]["conversationId"])
        self.assertEqual("partial", current["operationalState"]["status"])
        commit_build.assert_called_once()
        discard_build.assert_called_once()

    def test_summary_batch_is_capped_at_fifty_conversations(self):
        manager = GuiTaskManager()
        with self.assertRaisesRegex(ValueError, "50"):
            manager.start_summary_task([f"chat-{index}" for index in range(51)], {}, True)


class GuiCliTaskRecoveryTest(unittest.TestCase):
    def test_reordered_sidebar_failure_has_specific_safe_error(self):
        code, message = GuiTaskManager._classify_cli_failure(
            "Conversation row identity changed during sidebar scan", "sync-start"
        )
        self.assertEqual("sidebar_scan_reordered", code)
        self.assertIn("列表", message)

    def test_scan_mode_is_allowlisted_and_aggregate_result_is_persisted(self):
        completed = subprocess.CompletedProcess(
            args=[],
            returncode=0,
            stdout=json.dumps(
                {
                    "scan_mode": "quick",
                    "scan": {
                        "mode": "quick",
                        "observed_rows": 50,
                        "total_rows": 500,
                        "coverage_complete": False,
                        "stop_reason": "stable_tail",
                        "full_scan_recommended": False,
                        "recommendation_reasons": [],
                    },
                    "job": {"job_status": "idle"},
                }
            ),
            stderr="",
        )
        with tempfile.TemporaryDirectory() as directory:
            manager = GuiTaskManager(storage_dir=Path(directory) / "gui-tasks")
            with patch.object(manager, "_run_cli_process", return_value=completed) as run:
                task = manager.start_cli_task("sync-start", scan_mode="quick")
                current = self._wait_until_finished(manager, task["id"])

        self.assertFalse(task["restoreUnreadEnabled"])
        self.assertEqual("quick", current["scanMode"])
        self.assertEqual(50, current["observedRows"])
        self.assertEqual(500, current["totalRows"])
        self.assertEqual("stable_tail", current["stopReason"])
        self.assertEqual("quick", run.call_args.kwargs["env"]["WECOMCATCH_SCAN_MODE"])

    def test_restore_unread_capability_is_passed_only_to_authorized_sync_child(self):
        completed = subprocess.CompletedProcess(
            args=[], returncode=0, stdout='{"job":{"job_status":"idle"}}', stderr=""
        )
        with tempfile.TemporaryDirectory() as directory:
            manager = GuiTaskManager(storage_dir=Path(directory) / "gui-tasks")
            with patch.object(manager, "_run_cli_process", return_value=completed) as run:
                task = manager.start_cli_task("sync-start", restore_unread=True)
                current = self._wait_until_finished(manager, task["id"])

            recovered = GuiTaskManager(storage_dir=Path(directory) / "gui-tasks")
            recovered_task = next(item for item in recovered.snapshot() if item["id"] == task["id"])

        environment = run.call_args.kwargs["env"]
        self.assertEqual("1", environment["WECOMCATCH_RESTORE_UNREAD_V1"])
        self.assertTrue(task["restoreUnreadEnabled"])
        self.assertTrue(current["restoreUnreadEnabled"])
        self.assertTrue(recovered_task["restoreUnreadEnabled"])

    def test_sync_task_stays_running_until_archive_worker_finishes(self):
        monitor_entered = threading.Event()
        allow_worker_exit = threading.Event()
        status_calls = 0

        def archive_status():
            nonlocal status_calls
            status_calls += 1
            if status_calls == 1:
                monitor_entered.set()
                allow_worker_exit.wait(timeout=1)
                return {
                    "job_id": "archive-fictional-1",
                    "job_status": "running",
                    "target_count": 2,
                    "batch": {"status": "running", "task_count": 2, "completed": 0},
                }
            return {
                "job_id": "archive-fictional-1",
                "job_status": "exited",
                "target_count": 2,
                "batch": {"status": "complete", "task_count": 2, "completed": 2},
            }

        completed = subprocess.CompletedProcess(
            args=[],
            returncode=0,
            stdout=json.dumps(
                {
                    "job": {
                        "job_id": "archive-fictional-1",
                        "job_status": "running",
                        "target_count": 2,
                    }
                }
            ),
            stderr="",
        )
        with tempfile.TemporaryDirectory() as directory:
            manager = GuiTaskManager(
                storage_dir=Path(directory) / "gui-tasks",
                archive_status_interval_seconds=0.01,
            )
            with (
                patch.object(manager, "_run_cli_process", return_value=completed),
                patch("wecomcatch.jobs.archive_job_status", side_effect=archive_status),
            ):
                task = manager.start_cli_task("sync-start")
                self.assertTrue(monitor_entered.wait(timeout=1))
                running = next(item for item in manager.snapshot() if item["id"] == task["id"])
                self.assertEqual("running", running["status"])
                self.assertLess(running["progress"], 100)
                self.assertEqual("archive-fictional-1", running["jobId"])

                allow_worker_exit.set()
                finished = self._wait_until_finished(manager, task["id"])

            self.assertEqual("complete", finished["status"])
            self.assertEqual(100, finished["progress"])

    def test_archive_status_database_failure_reaches_terminal_state(self):
        completed = subprocess.CompletedProcess(
            args=[],
            returncode=0,
            stdout=json.dumps(
                {
                    "job": {
                        "job_id": "archive-fictional-unreadable",
                        "job_status": "running",
                        "target_count": 1,
                    }
                }
            ),
            stderr="",
        )
        with tempfile.TemporaryDirectory() as directory:
            manager = GuiTaskManager(
                storage_dir=Path(directory) / "gui-tasks",
                archive_status_interval_seconds=0.001,
            )
            with (
                patch.object(manager, "_run_cli_process", return_value=completed),
                patch(
                    "wecomcatch.jobs.archive_job_status",
                    side_effect=sqlite3.DatabaseError("synthetic database lock"),
                ),
            ):
                task = manager.start_cli_task("sync-start")
                finished = self._wait_until_finished(manager, task["id"])

        self.assertEqual("failed", finished["status"])
        self.assertEqual("archive_status_unavailable", finished["errorCode"])
        self.assertEqual(100, finished["progress"])

    def test_terminal_task_expires_and_removes_persisted_metadata(self):
        with tempfile.TemporaryDirectory() as directory:
            storage_dir = Path(directory) / "gui-tasks"
            storage_dir.mkdir(parents=True)
            task_id = "task-00000000-0000-0000-0000-000000000002"
            task_path = storage_dir / f"{task_id}.json"
            task_path.write_text(
                json.dumps(
                    {
                        "id": task_id,
                        "command": "sync-start",
                        "status": "failed",
                        "phase": "failed",
                        "progress": 100,
                        "startedAt": datetime.now(timezone.utc).isoformat(),
                        "finishedAt": datetime.now(timezone.utc).isoformat(),
                    }
                ),
                encoding="utf-8",
            )

            manager = GuiTaskManager(
                storage_dir=storage_dir,
                terminal_retention_seconds=0.02,
            )
            self.assertEqual(1, len(manager.snapshot()))

            events = manager.events_after(0, timeout=0.5)

            self.assertEqual("task-removed", events[-1]["type"])
            self.assertEqual(task_id, events[-1]["data"]["id"])
            self.assertEqual([], manager.snapshot())
            self.assertFalse(task_path.exists())

    def test_completed_archive_batch_with_isolated_failures_is_partial_not_failed(self):
        completed = subprocess.CompletedProcess(
            args=[],
            returncode=0,
            stdout=json.dumps(
                {
                    "job": {
                        "job_id": "archive-fictional-partial",
                        "job_status": "running",
                        "target_count": 2,
                    }
                }
            ),
            stderr="",
        )
        final_status = {
            "job_id": "archive-fictional-partial",
            "job_status": "exited",
            "target_count": 2,
            "batch": {
                "status": "partial",
                "task_count": 2,
                "completed": 1,
                "failed": 1,
                "partial": 0,
                "remaining": 0,
            },
        }
        with tempfile.TemporaryDirectory() as directory:
            manager = GuiTaskManager(
                storage_dir=Path(directory) / "gui-tasks",
                archive_status_interval_seconds=0.01,
            )
            with (
                patch.object(manager, "_run_cli_process", return_value=completed),
                patch("wecomcatch.jobs.archive_job_status", return_value=final_status),
            ):
                task = manager.start_cli_task("sync-start")
                finished = self._wait_until_finished(manager, task["id"])

            self.assertEqual("partial", finished["status"])
            self.assertEqual(100, finished["progress"])
            self.assertEqual(1, finished["completedCount"])
            self.assertEqual(1, finished["failedCount"])
            self.assertEqual("isolate", finished["failureStrategy"])
            self.assertEqual("archive_items_failed", finished["errorCode"])

    def test_retry_removes_previous_terminal_task_for_same_command(self):
        with tempfile.TemporaryDirectory() as directory:
            storage_dir = Path(directory) / "gui-tasks"
            storage_dir.mkdir(parents=True)
            old_task_id = "task-00000000-0000-0000-0000-000000000003"
            (storage_dir / f"{old_task_id}.json").write_text(
                json.dumps(
                    {
                        "id": old_task_id,
                        "command": "export",
                        "status": "failed",
                        "phase": "failed",
                        "progress": 100,
                        "startedAt": datetime.now(timezone.utc).isoformat(),
                        "finishedAt": datetime.now(timezone.utc).isoformat(),
                    }
                ),
                encoding="utf-8",
            )
            manager = GuiTaskManager(storage_dir=storage_dir)
            completed = subprocess.CompletedProcess(
                args=[], returncode=0, stdout='{"result":"complete"}', stderr=""
            )

            with patch.object(manager, "_run_cli_process", return_value=completed):
                task = manager.start_cli_task("export")
                self._wait_until_finished(manager, task["id"])

            self.assertNotIn(old_task_id, [item["id"] for item in manager.snapshot()])
            self.assertFalse((storage_dir / f"{old_task_id}.json").exists())

    def test_cli_failure_is_classified_without_persisting_private_stderr(self):
        private_stderr = "Accessibility permission is not granted for student-secret@example.test"
        with tempfile.TemporaryDirectory() as directory:
            storage_dir = Path(directory) / "gui-tasks"
            manager = GuiTaskManager(storage_dir=storage_dir)
            completed = subprocess.CompletedProcess(
                args=[], returncode=1, stdout="", stderr=private_stderr
            )
            with patch.object(manager, "_run_cli_process", return_value=completed):
                task = manager.start_cli_task("sync-start")
                current = self._wait_until_finished(manager, task["id"])

            self.assertEqual("failed", current["status"])
            self.assertEqual("accessibility_permission_required", current["errorCode"])
            self.assertEqual("需要在系统设置中授予 WCG 辅助功能权限", current["error"])
            persisted = (storage_dir / f"{task['id']}.json").read_text(encoding="utf-8")
            self.assertNotIn(private_stderr, persisted)
            self.assertNotIn("student-secret", persisted)

    def test_restart_closes_persisted_running_task(self):
        with tempfile.TemporaryDirectory() as directory:
            storage_dir = Path(directory) / "gui-tasks"
            storage_dir.mkdir(parents=True)
            task_id = "task-00000000-0000-0000-0000-000000000001"
            (storage_dir / f"{task_id}.json").write_text(
                json.dumps(
                    {
                        "id": task_id,
                        "command": "sync-start",
                        "status": "running",
                        "phase": "running",
                        "progress": 15,
                        "startedAt": "2026-08-08T07:42:15+00:00",
                        "result": {"conversationId": "private-conversation"},
                    }
                ),
                encoding="utf-8",
            )

            manager = GuiTaskManager(storage_dir=storage_dir)
            recovered = manager.snapshot()[0]

            self.assertEqual("failed", recovered["status"])
            self.assertEqual("backend_restarted", recovered["errorCode"])
            self.assertEqual(100, recovered["progress"])
            self.assertIsNotNone(recovered["finishedAt"])
            persisted = json.loads((storage_dir / f"{task_id}.json").read_text(encoding="utf-8"))
            self.assertNotIn("result", persisted)
            self.assertNotIn("private-conversation", json.dumps(persisted))

    def test_pipeline_task_stops_at_checkpoint_and_persists_safe_counts(self):
        checkpoint_entered = threading.Event()
        allow_checkpoint = threading.Event()

        def runner(_limit):
            checkpoint_entered.set()
            allow_checkpoint.wait(timeout=1)
            return {
                "completedDelta": 1,
                "attentionDelta": 1,
                "remainingCount": 4,
                "readyCount": 2,
                "hasMore": True,
                "progressToken": "checkpoint-1",
                "runId": "run-synthetic",
            }

        with tempfile.TemporaryDirectory() as directory:
            storage_dir = Path(directory) / "gui-tasks"
            operation_lock = threading.Lock()
            manager = GuiTaskManager(storage_dir=storage_dir)
            task = manager.start_pipeline_task(
                "triage-publish",
                runner,
                operation_lock=operation_lock,
                continuous=True,
            )
            self.assertTrue(checkpoint_entered.wait(timeout=1))
            stopping = manager.stop_task(task["id"])
            self.assertTrue(stopping["stopRequested"])
            allow_checkpoint.set()
            finished = self._wait_until_finished(manager, task["id"])
            recovered = GuiTaskManager(storage_dir=storage_dir)
            persisted = next(item for item in recovered.snapshot() if item["id"] == task["id"])

        self.assertEqual("stopped", finished["status"])
        self.assertEqual(1, finished["completedCount"])
        self.assertEqual(1, finished["attentionCount"])
        self.assertEqual(4, finished["remainingCount"])
        self.assertFalse(finished["stopRequested"])
        self.assertTrue(finished["restartable"])
        self.assertEqual(1, persisted["completedCount"])
        self.assertNotIn("result", persisted)
        self.assertTrue(operation_lock.acquire(blocking=False))
        operation_lock.release()

    def test_pipeline_task_does_not_start_when_initial_checkpoint_cannot_persist(self):
        runner_calls = 0

        def runner(_limit):
            nonlocal runner_calls
            runner_calls += 1
            return {}

        with tempfile.TemporaryDirectory() as directory:
            manager = GuiTaskManager(storage_dir=Path(directory) / "gui-tasks")
            operation_lock = threading.Lock()
            with patch.object(manager, "_persist_task_locked", return_value=False):
                with self.assertRaisesRegex(ValueError, "task_checkpoint_persist_failed"):
                    manager.start_pipeline_task(
                        "triage-publish",
                        runner,
                        operation_lock=operation_lock,
                    )

        self.assertEqual(0, runner_calls)
        self.assertEqual([], manager.snapshot())
        self.assertTrue(operation_lock.acquire(blocking=False))
        operation_lock.release()

    def test_pipeline_stops_if_a_completed_checkpoint_cannot_persist(self):
        runner_calls = 0

        def runner(_limit):
            nonlocal runner_calls
            runner_calls += 1
            return {
                "completedDelta": 1,
                "remainingCount": 3,
                "readyCount": 1,
                "hasMore": True,
                "progressToken": "checkpoint-1",
            }

        with tempfile.TemporaryDirectory() as directory:
            manager = GuiTaskManager(storage_dir=Path(directory) / "gui-tasks")
            operation_lock = threading.Lock()
            with patch.object(
                manager,
                "_persist_task_locked",
                side_effect=[True, True, False],
            ):
                task = manager.start_pipeline_task(
                    "triage-publish",
                    runner,
                    operation_lock=operation_lock,
                    continuous=True,
                )
                finished = self._wait_until_finished(manager, task["id"])

        self.assertEqual(1, runner_calls)
        self.assertEqual("failed", finished["status"])
        self.assertEqual("task_checkpoint_persist_failed", finished["errorCode"])
        self.assertFalse(finished["restartable"])
        self.assertEqual(1, finished["completedCount"])
        self.assertTrue(operation_lock.acquire(blocking=False))
        operation_lock.release()

    def test_bounded_triage_pipeline_honors_limit_across_checkpoints(self):
        checkpoint_limits = []
        completed = 0

        def runner(checkpoint_limit):
            nonlocal completed
            checkpoint_limits.append(checkpoint_limit)
            completed += checkpoint_limit
            return {
                "completedDelta": checkpoint_limit,
                "remainingCount": 20 - completed,
                "readyCount": 0,
                "hasMore": True,
                "progressToken": f"checkpoint-{completed}",
            }

        with tempfile.TemporaryDirectory() as directory:
            manager = GuiTaskManager(storage_dir=Path(directory) / "gui-tasks")
            task = manager.start_pipeline_task(
                "triage-publish",
                runner,
                operation_lock=threading.Lock(),
                continuous=False,
                limit=7,
            )
            finished = self._wait_until_finished(manager, task["id"])

        self.assertEqual([5, 2], checkpoint_limits)
        self.assertEqual("complete", finished["status"])
        self.assertEqual(7, finished["completedCount"])
        self.assertEqual(100, finished["progress"])
        self.assertEqual(13, finished["remainingCount"])

    def test_restarted_pipeline_is_interrupted_without_automatic_resume(self):
        with tempfile.TemporaryDirectory() as directory:
            storage_dir = Path(directory) / "gui-tasks"
            storage_dir.mkdir(parents=True)
            task_id = "task-00000000-0000-0000-0000-000000000004"
            task_path = storage_dir / f"{task_id}.json"
            task_path.write_text(
                json.dumps(
                    {
                        "id": task_id,
                        "command": "triage-publish",
                        "status": "running",
                        "phase": "semantic_triage",
                        "progress": None,
                        "startedAt": "2026-09-04T00:00:00+00:00",
                        "completedCount": 6,
                        "remainingCount": 11,
                        "readyCount": 2,
                        "publishedCount": 3,
                    }
                ),
                encoding="utf-8",
            )

            recovered = GuiTaskManager(storage_dir=storage_dir).snapshot()[0]
            persisted = json.loads(task_path.read_text(encoding="utf-8"))

        self.assertEqual("interrupted", recovered["status"])
        self.assertEqual("backend_restarted", recovered["errorCode"])
        self.assertTrue(recovered["restartable"])
        self.assertEqual(6, recovered["completedCount"])
        self.assertEqual(11, recovered["remainingCount"])
        self.assertEqual("interrupted", persisted["status"])

    def test_stop_interrupts_blocking_cli_subprocess(self):
        process_started = threading.Event()
        interrupted = threading.Event()

        class FakeProcess:
            pid = 4321
            returncode = None

            def communicate(self, timeout):
                if not interrupted.is_set():
                    raise subprocess.TimeoutExpired(["synthetic"], timeout)
                self.returncode = -signal.SIGINT
                return "", ""

            def terminate(self):
                interrupted.set()

        def start_process(*_args, **_kwargs):
            process_started.set()
            return FakeProcess()

        def interrupt_process(pid, sent_signal):
            self.assertEqual(4321, pid)
            self.assertEqual(signal.SIGINT, sent_signal)
            interrupted.set()

        with tempfile.TemporaryDirectory() as directory:
            manager = GuiTaskManager(storage_dir=Path(directory) / "gui-tasks")
            with (
                patch("wecomcatch.gui_tasks.subprocess.Popen", side_effect=start_process),
                patch("wecomcatch.gui_tasks.os.killpg", side_effect=interrupt_process) as killpg,
            ):
                task = manager.start_cli_task("export")
                self.assertTrue(process_started.wait(timeout=1))
                manager.stop_task(task["id"])
                finished = self._wait_until_finished(manager, task["id"])

        self.assertEqual("stopped", finished["status"])
        self.assertEqual("teacher_requested", finished["stopReason"])
        killpg.assert_called_once_with(4321, signal.SIGINT)

    def test_stop_signals_running_archive_worker_and_waits_for_exit(self):
        stop_signaled = threading.Event()
        archive_job = {
            "job_id": "archive-fictional-stop",
            "job_status": "running",
            "target_count": 1,
            "batch": {"status": "running", "task_count": 1, "completed": 0},
        }
        completed = subprocess.CompletedProcess(
            args=[],
            returncode=0,
            stdout=json.dumps({"job": archive_job}),
            stderr="",
        )

        def archive_status():
            if stop_signaled.is_set():
                return {**archive_job, "job_status": "exited"}
            return archive_job

        def stop_archive(job_id):
            self.assertEqual("archive-fictional-stop", job_id)
            stop_signaled.set()
            return {**archive_job, "stop_requested": True}

        with tempfile.TemporaryDirectory() as directory:
            manager = GuiTaskManager(
                storage_dir=Path(directory) / "gui-tasks",
                archive_status_interval_seconds=0.01,
            )
            with (
                patch.object(manager, "_run_cli_process", return_value=completed),
                patch("wecomcatch.jobs.archive_job_status", side_effect=archive_status),
                patch("wecomcatch.jobs.stop_archive_job", side_effect=stop_archive) as stop,
            ):
                task = manager.start_cli_task("sync-start")
                deadline = time.monotonic() + 1
                while time.monotonic() < deadline:
                    running = next(item for item in manager.snapshot() if item["id"] == task["id"])
                    if running.get("jobId") == "archive-fictional-stop":
                        break
                    time.sleep(0.01)
                manager.stop_task(task["id"])
                finished = self._wait_until_finished(manager, task["id"])

        self.assertEqual("stopped", finished["status"])
        self.assertTrue(stop_signaled.is_set())
        stop.assert_called_once_with("archive-fictional-stop")

    def test_running_target_title_stays_in_memory_and_clears_on_finish(self):
        monitor_entered = threading.Event()
        allow_worker_exit = threading.Event()
        calls = 0

        def archive_status():
            nonlocal calls
            calls += 1
            if calls == 1:
                return {
                    "job_id": "archive-target-1",
                    "job_status": "running",
                    "target_count": 3,
                    "batch": {
                        "status": "running",
                        "task_count": 3,
                        "completed": 1,
                        "running_tasks": [{"conversation_id": "conv-synthetic-1"}],
                    },
                }
            monitor_entered.set()
            allow_worker_exit.wait(timeout=1)
            return {
                "job_id": "archive-target-1",
                "job_status": "exited",
                "target_count": 3,
                "batch": {"status": "complete", "task_count": 3, "completed": 3},
            }

        completed = subprocess.CompletedProcess(
            args=[],
            returncode=0,
            stdout=json.dumps(
                {
                    "job": {
                        "job_id": "archive-target-1",
                        "job_status": "running",
                        "target_count": 3,
                        "batch": {
                            "status": "running",
                            "task_count": 3,
                            "completed": 1,
                            "running_tasks": [{"conversation_id": "conv-synthetic-1"}],
                        },
                    }
                }
            ),
            stderr="",
        )
        with tempfile.TemporaryDirectory() as directory:
            storage_dir = Path(directory) / "gui-tasks"
            manager = GuiTaskManager(
                storage_dir=storage_dir,
                archive_status_interval_seconds=0.01,
            )
            with (
                patch.object(manager, "_run_cli_process", return_value=completed),
                patch("wecomcatch.jobs.archive_job_status", side_effect=archive_status),
                patch.object(
                    GuiTaskManager,
                    "_resolve_running_target_title",
                    return_value="虚构演示群",
                ),
            ):
                task = manager.start_cli_task("sync-start")
                self.assertTrue(monitor_entered.wait(timeout=1))
                running = next(item for item in manager.snapshot() if item["id"] == task["id"])
                self.assertEqual("虚构演示群", running["currentTargetTitle"])
                persisted_running = (storage_dir / f"{task['id']}.json").read_text(encoding="utf-8")
                self.assertNotIn("currentTargetTitle", persisted_running)
                self.assertNotIn("虚构演示群", persisted_running)

                allow_worker_exit.set()
                finished = self._wait_until_finished(manager, task["id"])

            self.assertEqual("complete", finished["status"])
            self.assertIsNone(finished.get("currentTargetTitle"))
            persisted_done = (storage_dir / f"{task['id']}.json").read_text(encoding="utf-8")
            self.assertNotIn("currentTargetTitle", persisted_done)
            self.assertNotIn("虚构演示群", persisted_done)

    @staticmethod
    def _wait_until_finished(manager, task_id):
        deadline = time.monotonic() + 2
        current = None
        while time.monotonic() < deadline:
            current = next(item for item in manager.snapshot() if item["id"] == task_id)
            if current["status"] != "running":
                return current
            time.sleep(0.01)
        raise AssertionError(f"task did not finish: {current}")


if __name__ == "__main__":
    unittest.main()
