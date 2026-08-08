import json
import subprocess
import tempfile
import time
import unittest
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

        with patch(
            "wecomcatch.summary_service.summarize_incremental_conversation",
            side_effect=summarize,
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

    def test_summary_batch_is_capped_at_fifty_conversations(self):
        manager = GuiTaskManager()
        with self.assertRaisesRegex(ValueError, "50"):
            manager.start_summary_task([f"chat-{index}" for index in range(51)], {}, True)


class GuiCliTaskRecoveryTest(unittest.TestCase):
    def test_cli_failure_is_classified_without_persisting_private_stderr(self):
        private_stderr = "Accessibility permission is not granted for student-secret@example.test"
        with tempfile.TemporaryDirectory() as directory:
            storage_dir = Path(directory) / "gui-tasks"
            manager = GuiTaskManager(storage_dir=storage_dir)
            completed = subprocess.CompletedProcess(
                args=[], returncode=1, stdout="", stderr=private_stderr
            )
            with patch("wecomcatch.gui_tasks.subprocess.run", return_value=completed):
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
