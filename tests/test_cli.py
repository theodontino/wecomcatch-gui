import unittest
from contextlib import redirect_stdout
from io import StringIO
from unittest.mock import call, patch

from wecomcatch import cli


class CliScanTest(unittest.TestCase):
    def test_full_sidebar_scan_only_stabilizes_near_bottom(self):
        candidate = {
            "id": "ax-sidebar",
            "title": "Sidebar Chat",
            "identity_hint": "sidebar\\0one",
            "row_index": 1,
            "archive_filter": {"excluded": False},
        }
        with patch.object(cli, "initialize"), \
             patch.object(cli, "load_config", return_value={"application_names": ["WeCom"]}), \
             patch.object(cli, "inspect_conversations", return_value=("snapshot.json", {})) as inspect, \
             patch.object(cli, "conversation_candidates_from_rows", return_value=[candidate]), \
             patch.object(cli, "annotate_candidates", return_value=[candidate]), \
             patch.object(cli, "record_scan"), \
             patch.object(cli, "scan_coverage", return_value={
                 "registry_total": 1,
                 "observed_this_scan": 1,
                 "missing_from_registry": 0,
                 "filtered_count": 0,
             }), \
             patch("wecomcatch.navigation.get_conversation_scroll",
                   side_effect=[0.35, 0.0, 0.2, 0.4, 0.6, 0.99, 0.99, 0.99]), \
             patch("wecomcatch.navigation.scroll_conversation_list") as scroll, \
             patch("time.sleep"):
            with redirect_stdout(StringIO()):
                result = cli.command_scan_full_sidebar()

        self.assertEqual(0, result)
        self.assertEqual(7, inspect.call_count)
        self.assertEqual(call(0.0, ["WeCom"]), scroll.call_args_list[0])
        self.assertEqual(call(0.35, ["WeCom"]), scroll.call_args_list[-1])


if __name__ == "__main__":
    unittest.main()
