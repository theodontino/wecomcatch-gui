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

    def test_sidebar_scroll_fallback_uses_visible_only_rows(self):
        config = {
            "application_names": ["WeCom"],
            "conversation_navigation": {"sidebar_settle_seconds": 0.0, "scroll_probe_offsets": [0]},
        }
        expected = {"id": "conv-a", "title": "A", "subtitle": "sub"}
        candidates = [
            {
                "id": "conv-a",
                "title": "A",
                "subtitle": "sub",
                "row_index": 12,
                "identity_ambiguous": False,
            }
        ]
        with (
            patch.object(
                workflow,
                "select_existing_conversation",
                side_effect=[
                    RuntimeError("Conversation row is outside the guarded table"),
                    {"ok": True},
                ],
            ),
            patch.object(workflow, "scroll_conversation_list"),
            patch.object(
                workflow,
                "inspect_conversations",
                return_value=(Path("rows.json"), {"rows": []}),
            ) as inspect_convs,
            patch.object(workflow, "conversation_candidates_from_rows", return_value=candidates),
            patch.object(workflow, "resolve_conversation_candidate", return_value=candidates[0]),
            patch.object(workflow.time, "sleep"),
        ):
            result = workflow._select_target_conversation(12, config, expected, candidates)

        self.assertEqual("sidebar_scroll", result["selection_strategy"])
        self.assertTrue(inspect_convs.call_args.kwargs.get("visible_only"))


if __name__ == "__main__":
    unittest.main()
