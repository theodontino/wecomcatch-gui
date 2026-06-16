import unittest
from unittest.mock import patch

from wecomcatch.navigation import (
    get_message_scroll,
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


if __name__ == "__main__":
    unittest.main()
