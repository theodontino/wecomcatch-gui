import unittest
from pathlib import Path
from subprocess import CompletedProcess
from unittest.mock import patch

from wecomcatch.navigation import (
    get_message_scroll,
    read_conversation_rows,
    read_visible_messages,
    scroll_conversation_list,
    scroll_message_history,
    select_existing_conversation,
)


class NavigationGuardTest(unittest.TestCase):
    def test_rejects_negative_row_without_invoking_native_tool(self):
        with patch("wecomcatch.navigation.subprocess.run") as run:
            with self.assertRaisesRegex(RuntimeError, "non-negative"):
                select_existing_conversation(-1, ["WeCom"])
            run.assert_not_called()

    def test_rejects_scroll_outside_normalized_range(self):
        with self.assertRaisesRegex(RuntimeError, "0..1"):
            scroll_message_history(1.1, ["WeCom"])

    def test_rejects_conversation_scroll_outside_normalized_range(self):
        with self.assertRaisesRegex(RuntimeError, "0..1"):
            scroll_conversation_list(-0.1, ["WeCom"])

    def test_get_scroll_is_available(self):
        self.assertTrue(callable(get_message_scroll))

    def test_visible_reader_is_available(self):
        self.assertTrue(callable(read_visible_messages))

    def test_conversation_reader_combines_scroll_and_visible_row_read(self):
        completed = CompletedProcess(
            args=[],
            returncode=0,
            stdout='{"ok": true, "rows": [], "scroll_value": 0.5}',
            stderr="",
        )
        with patch("wecomcatch.navigation.build_navigation_tool",
                   return_value=Path("/tmp/axnavigate")), \
             patch("wecomcatch.navigation.subprocess.run", return_value=completed) as run:
            payload = read_conversation_rows(
                ["WeCom"], scroll_value=0.5, visible_only=True
            )

        self.assertEqual(0.5, payload["scroll_value"])
        self.assertEqual(
            ["/tmp/axnavigate", "--list-visible-conversations",
             "--scroll-conversations", "0.5", "WeCom"],
            run.call_args.args[0],
        )


if __name__ == "__main__":
    unittest.main()
