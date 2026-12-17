import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from wecomcatch import history
from wecomcatch.history import _capture, load_current_to_top


def _config():
    return {
        "application_names": ["WeCom"],
        "accessibility_max_depth": 14,
        "accessibility_max_children": 5000,
        "history_scan": {
            "top_load_seconds": 2.0,
            "fast_top_max_rounds": 10,
            "fast_top_stable_rounds": 2,
            "fast_top_epsilon": 0.0001,
        },
    }


def _extracted(contents, time_context="10:00"):
    return {
        "conversation": {"id": "conv-1", "title": "合成会话"},
        "messages": [
            {
                "id": f"m-{idx}",
                "conversation_id": "conv-1",
                "content": text,
                "message_type": "text",
                "direction": "incoming",
                "time_context": time_context,
                "source_row": idx,
                "extracted_at": "2026-12-01T10:00:00+08:00",
            }
            for idx, text in enumerate(contents)
        ],
    }


def _baseline_rows(contents, time_context="10:00"):
    return {
        "eligible": True,
        "rows": [
            {
                "message_type": "text",
                "content": text,
                "sent_at": None,
                "time_context": time_context,
            }
            for text in contents
        ],
    }


class HistoryCaptureTest(unittest.TestCase):
    def test_tail_must_not_skip_missing_history(self):
        old = _baseline_rows(["a", "b", "missing", "c", "d"])["rows"]
        new = _extracted(["a", "b", "c", "d", "new"])["messages"]
        self.assertFalse(history._has_gapless_tail_overlap(old, new))

    def test_module_imports(self):
        self.assertTrue(callable(_capture))

    def test_incremental_tail_short_circuits_without_scrolling(self):
        baseline = _baseline_rows(["m0", "m1", "m2", "m3", "m4"])
        with (
            TemporaryDirectory() as directory,
            patch.object(history, "RUNS_DIR", Path(directory) / "runs"),
            patch.object(history, "CONVERSATIONS_DIR", Path(directory) / "convs"),
            patch.object(history, "initialize"),
            patch.object(history, "conversation_incremental_baseline", return_value=baseline),
            patch.object(history, "get_message_scroll", return_value=1.0),
            patch.object(history, "scroll_message_history") as scroll,
            patch.object(history, "inspect", return_value=(Path("snap.json"), {})),
            patch.object(
                history,
                "extract_current_conversation",
                return_value=_extracted(["m1", "m2", "m3", "m4", "m5"]),
            ),
            patch.object(history, "merge_messages", return_value={"inserted": 1}) as merge,
        ):
            report = load_current_to_top(_config(), {"id": "conv-1", "title": "合成会话"})

        self.assertEqual("complete", report["status"])
        self.assertTrue(report["incremental_short_circuit"])
        scroll.assert_not_called()
        self.assertTrue(merge.call_args.kwargs["incremental_tail"])

    def test_short_or_timestamp_mismatched_overlap_falls_back_to_top_scroll(self):
        baseline = _baseline_rows(["m0", "m1", "m2", "m3"], time_context="10:00")
        clock = {"now": 0.0}

        def advance(seconds):
            clock["now"] += seconds

        for label, snapshot in (
            ("fewer_than_4_matches", _extracted(["m1", "m2", "m3", "m4"], time_context="10:00")),
            (
                "timestamp_mismatch",
                _extracted(["m0", "m1", "m2", "m3", "m4"], time_context="11:30"),
            ),
        ):
            with self.subTest(label=label):
                clock["now"] = 0.0
                with (
                    TemporaryDirectory() as directory,
                    patch.object(history, "RUNS_DIR", Path(directory) / "runs"),
                    patch.object(history, "CONVERSATIONS_DIR", Path(directory) / "convs"),
                    patch.object(history, "initialize"),
                    patch.object(
                        history, "conversation_incremental_baseline", return_value=baseline
                    ),
                    patch.object(history, "get_message_scroll", return_value=0.0),
                    patch.object(history, "scroll_message_history") as scroll,
                    patch.object(history, "inspect", return_value=(Path("snap.json"), {})),
                    patch.object(
                        history,
                        "extract_current_conversation",
                        return_value=snapshot,
                    ),
                    patch.object(history, "merge_messages", return_value={"inserted": 1}) as merge,
                    patch.object(history.time, "sleep", side_effect=advance),
                    patch.object(history.time, "monotonic", side_effect=lambda: clock["now"]),
                ):
                    report = load_current_to_top(_config(), {"id": "conv-1", "title": "合成会话"})

                self.assertEqual("complete", report["status"])
                self.assertFalse(report.get("incremental_short_circuit", False))
                self.assertGreaterEqual(scroll.call_count, 2)
                self.assertFalse(merge.call_args.kwargs["incremental_tail"])

    def test_missing_overlap_falls_back_to_top_scroll(self):
        baseline = _baseline_rows(["old-0", "old-1", "old-2", "old-3"])
        clock = {"now": 0.0}

        def advance(seconds):
            clock["now"] += seconds

        with (
            TemporaryDirectory() as directory,
            patch.object(history, "RUNS_DIR", Path(directory) / "runs"),
            patch.object(history, "CONVERSATIONS_DIR", Path(directory) / "convs"),
            patch.object(history, "initialize"),
            patch.object(history, "conversation_incremental_baseline", return_value=baseline),
            patch.object(history, "get_message_scroll", return_value=0.0),
            patch.object(history, "scroll_message_history") as scroll,
            patch.object(history, "inspect", return_value=(Path("snap.json"), {})),
            patch.object(
                history,
                "extract_current_conversation",
                return_value=_extracted(["new-10", "new-11", "new-12", "new-13"]),
            ),
            patch.object(history, "merge_messages", return_value={"inserted": 4}) as merge,
            patch.object(history.time, "sleep", side_effect=advance),
            patch.object(history.time, "monotonic", side_effect=lambda: clock["now"]),
        ):
            report = load_current_to_top(_config(), {"id": "conv-1", "title": "合成会话"})

        self.assertEqual("complete", report["status"])
        self.assertFalse(report.get("incremental_short_circuit", False))
        self.assertGreaterEqual(scroll.call_count, 2)
        self.assertFalse(merge.call_args.kwargs["incremental_tail"])

    def test_incremental_scroll_stops_as_soon_as_baseline_tail_overlaps(self):
        baseline = _baseline_rows(["m0", "m1", "m2", "m3", "m4"])
        clock = {"now": 0.0}

        def advance(seconds):
            clock["now"] += seconds

        # First inspect (initial screen): only new messages -> no overlap.
        # Round 1 scroll loads earlier history (scroll deflects to 0.45 -> loaded=True).
        # Second inspect after round 1 includes m1..m4 + new messages -> stops immediately!
        scroll_values = iter([1.0, 1.0, 0.45])
        extracted_snapshots = iter(
            [
                _extracted(["m5", "m6", "m7", "m8"]),
                _extracted(["m0", "m1", "m2", "m3", "m4", "m5", "m6", "m7", "m8"]),
            ]
        )
        with (
            TemporaryDirectory() as directory,
            patch.object(history, "RUNS_DIR", Path(directory) / "runs"),
            patch.object(history, "CONVERSATIONS_DIR", Path(directory) / "convs"),
            patch.object(history, "initialize"),
            patch.object(history, "conversation_incremental_baseline", return_value=baseline),
            patch.object(history, "get_message_scroll", side_effect=lambda *_: next(scroll_values)),
            patch.object(history, "scroll_message_history") as scroll,
            patch.object(history, "inspect", return_value=(Path("snap.json"), {})),
            patch.object(
                history,
                "extract_current_conversation",
                side_effect=lambda *_: next(extracted_snapshots),
            ),
            patch.object(
                history,
                "merge_messages",
                return_value={"inserted": 4, "inserted_message_ids": ["id-5", "id-6"]},
            ) as merge,
            patch.object(history.time, "sleep", side_effect=advance),
            patch.object(history.time, "monotonic", side_effect=lambda: clock["now"]),
        ):
            report = load_current_to_top(_config(), {"id": "conv-1", "title": "合成会话"})

        self.assertEqual("complete", report["status"])
        self.assertTrue(report["incremental_short_circuit"])
        self.assertEqual(1, report["incremental_stop_round"])
        self.assertEqual(["id-5", "id-6"], report["inserted_message_ids"])
        # 1 scroll to top + 1 restore scroll in finally
        self.assertEqual(2, scroll.call_count)
        self.assertTrue(merge.call_args.kwargs["incremental_tail"])

    def test_reuses_initial_snapshot_without_duplicate_inspect(self):
        baseline = _baseline_rows(["m0", "m1", "m2", "m3", "m4"])
        initial_snap = {
            "path": Path("selection-probe.json"),
            "extracted": _extracted(["m1", "m2", "m3", "m4", "m5"]),
        }
        with (
            TemporaryDirectory() as directory,
            patch.object(history, "RUNS_DIR", Path(directory) / "runs"),
            patch.object(history, "CONVERSATIONS_DIR", Path(directory) / "convs"),
            patch.object(history, "initialize"),
            patch.object(history, "conversation_incremental_baseline", return_value=baseline),
            patch.object(history, "get_message_scroll", return_value=1.0),
            patch.object(history, "scroll_message_history") as scroll,
            patch.object(history, "inspect") as inspect_call,
            patch.object(
                history,
                "merge_messages",
                return_value={"inserted": 1, "inserted_message_ids": ["id-5"]},
            ),
        ):
            report = load_current_to_top(
                _config(),
                {"id": "conv-1", "title": "合成会话"},
                initial_snapshot=initial_snap,
            )

        self.assertEqual("complete", report["status"])
        self.assertTrue(report["incremental_short_circuit"])
        inspect_call.assert_not_called()
        scroll.assert_not_called()


if __name__ == "__main__":
    unittest.main()
