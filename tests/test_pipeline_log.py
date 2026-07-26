import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from wecomcatch import cli, gui_database


class PipelineLogTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.database_path = Path(self.temp.name) / "gui.sqlite3"
        self.path_patch = patch.object(
            gui_database, "GUI_DATABASE_PATH", self.database_path
        )
        self.path_patch.start()

    def tearDown(self):
        self.path_patch.stop()
        self.temp.cleanup()

    def test_records_privacy_safe_run_and_events(self):
        run = gui_database.start_pipeline_run(
            "source-1",
            model_profile_id="triage-local",
            model_name="qwen/qwen3.6-35b-a3b",
        )
        gui_database.update_pipeline_run(
            run["id"],
            "checkpoint",
            gated_count=250,
            processed_delta=100,
            pending_count=150,
            ready_count=37,
            archived_count=60,
            needs_triage_count=3,
            pending_alignment_count=0,
            duration_delta_ms=120_000,
        )
        event = gui_database.record_pipeline_event(
            "semantic_triage",
            "checkpoint",
            source_id="source-1",
            run_id=run["id"],
            item_count=100,
            duration_ms=120_000,
            metrics={
                "processedCount": 100,
                "remainingCount": 150,
                "readyCount": 37,
                "archivedCount": 60,
                "needsTriageCount": 3,
                "pendingAlignmentCount": 0,
                "pendingCount": 150,
                "deliveredCount": 0,
                "failedCount": 3,
                "hasMore": True,
            },
        )

        snapshot = gui_database.pipeline_log_snapshot(5, 10)
        self.assertEqual("checkpoint", snapshot["runs"][0]["status"])
        self.assertEqual(100, snapshot["runs"][0]["processed_count"])
        self.assertEqual(150, snapshot["runs"][0]["pending_count"])
        self.assertEqual(100, event["item_count"])
        self.assertEqual(3, event["metrics"]["failedCount"])
        self.assertFalse(snapshot["privacy"]["containsMessageBodies"])
        self.assertFalse(
            snapshot["privacy"]["containsStudentOrConversationIdentifiers"]
        )

        serialized = json.dumps(snapshot, ensure_ascii=False)
        self.assertNotIn("conversationId", serialized)
        self.assertNotIn("studentId", serialized)
        self.assertNotIn("messageIds", serialized)

    def test_rejects_metrics_that_could_leak_business_identifiers(self):
        run = gui_database.start_pipeline_run("source-1")
        for forbidden_key in ("conversationId", "studentId", "messageIds", "content"):
            with self.subTest(forbidden_key=forbidden_key), self.assertRaises(ValueError):
                gui_database.record_pipeline_event(
                    "semantic_triage",
                    "completed",
                    source_id="source-1",
                    run_id=run["id"],
                    metrics={forbidden_key: "sensitive"},
                )

    def test_cli_returns_structured_agent_readable_snapshot(self):
        gui_database.start_pipeline_run("source-1")
        output = io.StringIO()
        with redirect_stdout(output):
            exit_code = cli.command_pipeline_log(5, 10)
        payload = json.loads(output.getvalue())

        self.assertEqual(0, exit_code)
        self.assertEqual(1, len(payload["runs"]))
        self.assertEqual([], payload["events"])

    def test_explicit_review_data_deletion_removes_pipeline_logs(self):
        run = gui_database.start_pipeline_run("source-1")
        gui_database.record_pipeline_event(
            "roster_gate",
            "noop",
            source_id="source-1",
            run_id=run["id"],
        )

        deleted = gui_database.delete_review_data()
        snapshot = gui_database.pipeline_log_snapshot()

        self.assertEqual(1, deleted["pipelineRuns"])
        self.assertEqual(1, deleted["pipelineEvents"])
        self.assertEqual([], snapshot["runs"])
        self.assertEqual([], snapshot["events"])


if __name__ == "__main__":
    unittest.main()
