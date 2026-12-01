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


def _extracted(contents):
    return {
        "conversation": {"id": "conv-1", "title": "合成会话"},
        "messages": [
            {
                "id": f"m-{idx}",
                "conversation_id": "conv-1",
                "content": text,
                "message_type": "text",
                "direction": "incoming",
                "time_context": "10:00",
                "source_row": idx,
                "extracted_at": "2026-12-01T10:00:00+08:00",
            }
            for idx, text in enumerate(contents)
        ],
    }


class HistoryCaptureTest(unittest.TestCase):
    def test_module_imports(self):
        self.assertTrue(callable(_capture))

    def test_incremental_tail_short_circuits_without_scrolling(self):
        baseline = {
            "eligible": True,
            "keys": [("text", "m0"), ("text", "m1"), ("text", "m2")],
        }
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
                return_value=_extracted(["m1", "m2", "m3"]),
            ),
            patch.object(history, "merge_messages", return_value={"inserted": 1}) as merge,
        ):
            report = load_current_to_top(_config(), {"id": "conv-1", "title": "合成会话"})

        self.assertEqual("complete", report["status"])
        self.assertTrue(report["incremental_short_circuit"])
        scroll.assert_not_called()
        self.assertTrue(merge.call_args.kwargs["incremental_tail"])

    def test_missing_overlap_falls_back_to_top_scroll(self):
        baseline = {
            "eligible": True,
            "keys": [("text", "old-0"), ("text", "old-1"), ("text", "old-2")],
        }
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
                return_value=_extracted(["new-10", "new-11"]),
            ),
            patch.object(history, "merge_messages", return_value={"inserted": 2}) as merge,
            patch.object(history.time, "sleep", side_effect=advance),
            patch.object(history.time, "monotonic", side_effect=lambda: clock["now"]),
        ):
            report = load_current_to_top(_config(), {"id": "conv-1", "title": "合成会话"})

        self.assertEqual("complete", report["status"])
        self.assertFalse(report.get("incremental_short_circuit", False))
        self.assertGreaterEqual(scroll.call_count, 2)
        self.assertFalse(merge.call_args.kwargs["incremental_tail"])


if __name__ == "__main__":
    unittest.main()
