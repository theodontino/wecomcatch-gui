import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from wecomcatch import workflow
from wecomcatch.workflow import archive_conversation_row


class WorkflowTest(unittest.TestCase):
    def test_archive_row_entrypoint_exists(self):
        self.assertTrue(callable(archive_conversation_row))

    def test_direction_failure_does_not_discard_completed_text_history(self):
        config = {"application_names": ["WeCom"]}
        expected = {"id": "conversation", "title": "A", "row_index": 1}
        with TemporaryDirectory() as directory, \
             patch.object(workflow, "RUNS_DIR", Path(directory)), \
             patch.object(workflow, "initialize"), \
             patch.object(workflow, "_select_target_conversation", return_value={"ok": True}), \
             patch.object(workflow, "load_current_to_top", return_value={
                 "report_path": "history.json",
                 "conversation_id": "conversation",
                 "status": "complete",
             }), \
             patch.object(workflow, "classify_current_directions", side_effect=RuntimeError("Guarded message scrollbar not found")), \
             patch.object(workflow, "set_conversation_status") as set_status:
            report = archive_conversation_row(
                1,
                config,
                expected_conversation=expected,
                restore_original=False,
            )

        self.assertEqual("complete", report["status"])
        self.assertEqual("partial", report["direction_status"])
        self.assertIn("Guarded message scrollbar not found", report["direction_error"])
        set_status.assert_called_once_with("conversation", "complete")


if __name__ == "__main__":
    unittest.main()
