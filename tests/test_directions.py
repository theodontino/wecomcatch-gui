import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from wecomcatch import directions


class DirectionScanTest(unittest.TestCase):
    def test_skips_ui_scan_when_all_text_directions_are_known(self):
        coverage = {
            "text_total": 3,
            "text_known": 3,
            "text_unknown": 0,
            "non_text_total": 1,
        }
        with TemporaryDirectory() as directory, \
             patch.object(directions, "RUNS_DIR", Path(directory)), \
             patch.object(directions, "initialize"), \
             patch.object(directions, "direction_coverage", return_value=coverage), \
             patch.object(directions, "direction_counts", return_value={"incoming": 2, "outgoing": 1}), \
             patch.object(directions, "get_message_scroll") as get_scroll:
            report = directions.classify_current_directions(
                {"application_names": ["WeCom"]},
                {"id": "conversation", "title": "A"},
            )

        self.assertEqual("complete", report["status"])
        self.assertEqual("no_unknown_text_directions", report["skipped_reason"])
        get_scroll.assert_not_called()


if __name__ == "__main__":
    unittest.main()
