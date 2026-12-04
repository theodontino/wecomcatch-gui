import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from wecomcatch import directions


class DirectionScanTest(unittest.TestCase):
    def test_reordered_ambiguous_ax_candidate_is_rejected(self):
        with self.assertRaisesRegex(RuntimeError, "not uniquely resolvable"):
            directions._validated_conversation(
                {"id": "ax-new-occurrence", "title": "A", "subtitle": "最新"},
                {
                    "id": "archive-stable-id",
                    "title": "A",
                    "subtitle": "最新",
                    "identity_ambiguous": True,
                },
            )

    def test_skips_ui_scan_when_all_text_directions_are_known(self):
        coverage = {
            "text_total": 3,
            "text_known": 3,
            "text_unknown": 0,
            "non_text_total": 1,
        }
        with (
            TemporaryDirectory() as directory,
            patch.object(directions, "RUNS_DIR", Path(directory)),
            patch.object(directions, "initialize"),
            patch.object(
                directions, "inspect", return_value=(Path(directory) / "snapshot.json", {})
            ),
            patch.object(
                directions,
                "extract_current_conversation",
                return_value={
                    "conversation": {"id": "conversation", "title": "A", "subtitle": None}
                },
            ),
            patch.object(directions, "direction_coverage", return_value=coverage),
            patch.object(
                directions, "direction_counts", return_value={"incoming": 2, "outgoing": 1}
            ),
            patch.object(directions, "get_message_scroll") as get_scroll,
        ):
            report = directions.classify_current_directions(
                {"application_names": ["WeCom"]},
                {"id": "conversation", "title": "A"},
            )

        self.assertEqual("complete", report["status"])
        self.assertEqual("no_unknown_text_directions", report["skipped_reason"])
        get_scroll.assert_not_called()

    def test_unknown_residue_is_partial_and_not_complete(self):
        coverage = {"text_total": 1, "text_known": 0, "text_unknown": 1, "non_text_total": 0}
        page = {"viewport_height": 100, "table_height": 100}
        message = {
            "conversation_id": "conversation",
            "source_row": 1,
            "content": "未知方向",
            "direction": "unknown",
        }
        with (
            TemporaryDirectory() as directory,
            patch.object(directions, "RUNS_DIR", Path(directory)),
            patch.object(directions, "initialize"),
            patch.object(
                directions, "inspect", return_value=(Path(directory) / "snapshot.json", {})
            ),
            patch.object(
                directions,
                "extract_current_conversation",
                return_value={
                    "conversation": {"id": "conversation", "title": "A", "subtitle": None}
                },
            ),
            patch.object(directions, "direction_coverage", return_value=coverage),
            patch.object(directions, "direction_counts", return_value={"unknown": 1}),
            patch.object(directions, "get_message_scroll", return_value=0),
            patch.object(directions, "read_visible_messages", return_value=page),
            patch.object(directions, "normalize_visible_messages", return_value=[message]),
            patch.object(directions, "merge_messages", return_value={"updated": 0}),
            patch.object(directions, "scroll_message_history"),
            patch.object(directions.time, "sleep"),
        ):
            report = directions.classify_current_directions(
                {
                    "application_names": ["WeCom"],
                    "direction_scan": {"page_overlap": 1, "max_pages": 1, "settle_seconds": 0},
                },
                {"id": "conversation", "title": "A"},
            )

        self.assertEqual("partial", report["status"])
        self.assertEqual("direction_coverage_incomplete", report["error_code"])

    def test_scans_reverse_from_bottom_and_stops_early_after_resolving_tail(self):
        page = {"viewport_height": 100, "table_height": 300, "rows": [{"source_index": 1}]}
        message = {
            "conversation_id": "conversation",
            "source_row": 1,
            "content": "最新一条",
            "direction": "incoming",
        }
        with (
            TemporaryDirectory() as directory,
            patch.object(directions, "RUNS_DIR", Path(directory)),
            patch.object(directions, "initialize"),
            patch.object(
                directions, "inspect", return_value=(Path(directory) / "snapshot.json", {})
            ) as inspect_call,
            patch.object(
                directions,
                "extract_current_conversation",
                return_value={
                    "conversation": {"id": "conversation", "title": "A", "subtitle": None}
                },
            ),
            patch.object(
                directions,
                "direction_coverage",
                side_effect=[
                    {"text_total": 5, "text_known": 4, "text_unknown": 1, "non_text_total": 0},
                    {"text_total": 5, "text_known": 5, "text_unknown": 0, "non_text_total": 0},
                    {"text_total": 5, "text_known": 5, "text_unknown": 0, "non_text_total": 0},
                ],
            ),
            patch.object(directions, "direction_counts", return_value={"incoming": 5}),
            patch.object(directions, "get_message_scroll", return_value=0.0),
            patch.object(directions, "read_visible_messages", return_value=page),
            patch.object(directions, "normalize_visible_messages", return_value=[message]),
            patch.object(directions, "merge_messages", return_value={"updated": 1}),
            patch.object(directions, "scroll_message_history") as scroll_call,
            patch.object(directions.time, "sleep"),
        ):
            report = directions.classify_current_directions(
                {
                    "application_names": ["WeCom"],
                    "direction_scan": {"page_overlap": 0.8, "max_pages": 10, "settle_seconds": 0},
                },
                {"id": "conversation", "title": "A"},
            )

        self.assertEqual("complete", report["status"])
        self.assertTrue(report.get("stopped_early"))
        self.assertEqual(1, report["page_count"])
        self.assertEqual(1.0, scroll_call.call_args_list[0].args[0])
        self.assertEqual(2, inspect_call.call_count)

    def test_incremental_scope_skips_when_no_new_messages(self):
        with (
            TemporaryDirectory() as directory,
            patch.object(directions, "RUNS_DIR", Path(directory)),
            patch.object(directions, "initialize"),
            patch.object(directions, "inspect") as inspect_call,
            patch.object(directions, "direction_counts", return_value={"incoming": 5}),
            patch.object(directions, "get_message_scroll") as get_scroll,
        ):
            report = directions.classify_current_directions(
                {"application_names": ["WeCom"]},
                {"id": "conversation", "title": "A"},
                verified_conversation={"id": "conversation", "title": "A"},
                target_message_ids=[],
            )

        self.assertEqual("complete", report["status"])
        self.assertEqual("no_new_incremental_messages", report["skipped_reason"])
        self.assertTrue(report["incremental_scope"])
        inspect_call.assert_not_called()
        get_scroll.assert_not_called()

    def test_incremental_scope_stops_when_new_messages_resolved(self):
        page = {"viewport_height": 100, "table_height": 500, "rows": [{"source_index": 5}]}
        message = {
            "conversation_id": "conversation",
            "source_row": 5,
            "content": "新消息",
            "direction": "incoming",
        }
        with (
            TemporaryDirectory() as directory,
            patch.object(directions, "RUNS_DIR", Path(directory)),
            patch.object(directions, "initialize"),
            patch.object(
                directions, "inspect", return_value=(Path(directory) / "snapshot.json", {})
            ) as inspect_call,
            patch.object(
                directions,
                "extract_current_conversation",
                return_value={
                    "conversation": {"id": "conversation", "title": "A", "subtitle": None}
                },
            ),
            patch.object(
                directions,
                "direction_coverage_for_ids",
                side_effect=[
                    {"text_total": 1, "text_known": 0, "text_unknown": 1, "non_text_total": 0},
                    {"text_total": 1, "text_known": 1, "text_unknown": 0, "non_text_total": 0},
                    {"text_total": 1, "text_known": 1, "text_unknown": 0, "non_text_total": 0},
                ],
            ) as scoped_cov,
            patch.object(directions, "direction_counts", return_value={"incoming": 5}),
            patch.object(directions, "get_message_scroll", return_value=1.0),
            patch.object(directions, "read_visible_messages", return_value=page),
            patch.object(directions, "normalize_visible_messages", return_value=[message]),
            patch.object(directions, "merge_messages", return_value={"updated": 1}),
            patch.object(directions, "scroll_message_history"),
            patch.object(directions.time, "sleep"),
        ):
            report = directions.classify_current_directions(
                {
                    "application_names": ["WeCom"],
                    "direction_scan": {"page_overlap": 0.8, "max_pages": 10, "settle_seconds": 0},
                },
                {"id": "conversation", "title": "A"},
                verified_conversation={"id": "conversation", "title": "A"},
                target_message_ids=["msg-new-1"],
            )

        self.assertEqual("complete", report["status"])
        self.assertTrue(report["stopped_early"])
        self.assertEqual(1, report["page_count"])
        self.assertEqual(3, scoped_cov.call_count)
        # Only 1 verification inspect inside the single scanned page (initial inspect skipped!)
        self.assertEqual(1, inspect_call.call_count)


if __name__ == "__main__":
    unittest.main()
