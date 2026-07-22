import time
import unittest
from unittest.mock import patch

from wecomcatch.gui_tasks import GuiTaskManager


class GuiSummaryTaskTest(unittest.TestCase):
    def test_summary_batch_continues_after_one_conversation_fails(self):
        manager = GuiTaskManager()

        def summarize(conversation_id, *_args, **_kwargs):
            if conversation_id == "chat-fail":
                raise RuntimeError("model request failed")
            return {
                "status": "summarized", "remainingMessageCount": 0,
                "summary": {"id": f"summary-{conversation_id}"},
            }

        with patch(
            "wecomcatch.summary_service.summarize_incremental_conversation",
            side_effect=summarize,
        ):
            task = manager.start_summary_task(
                ["chat-ok", "chat-fail"], {"model": "test"}, True
            )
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
            manager.start_summary_task(
                [f"chat-{index}" for index in range(51)], {}, True
            )


if __name__ == "__main__":
    unittest.main()
