import unittest

from wecomcatch.visible import normalize_visible_messages


class VisibleMessagesTest(unittest.TestCase):
    def test_uses_table_center_for_direction(self):
        payload = {
            "table_x": 100,
            "table_width": 600,
            "rows": [
                {
                    "source_index": 1,
                    "nodes": [
                        {
                            "role": "AXTextArea",
                            "value": "left",
                            "position": {"x": 120, "y": 0},
                            "size": {"width": 100, "height": 20},
                        }
                    ],
                },
                {
                    "source_index": 2,
                    "nodes": [
                        {
                            "role": "AXTextArea",
                            "value": "right",
                            "position": {"x": 550, "y": 0},
                            "size": {"width": 100, "height": 20},
                        }
                    ],
                },
            ],
        }
        messages = normalize_visible_messages(payload, "conversation")
        self.assertEqual(["incoming", "outgoing"], [item["direction"] for item in messages])

    def test_resolves_visible_message_timestamp_in_wecom_timezone(self):
        payload = {
            "table_x": 100,
            "table_width": 600,
            "rows": [
                {
                    "source_index": 1,
                    "nodes": [
                        {"role": "AXStaticText", "value": "2026年6月18日 下午 3:00"},
                        {
                            "role": "AXTextArea",
                            "value": "hello",
                            "position": {"x": 120, "y": 0},
                            "size": {"width": 100, "height": 20},
                        },
                    ],
                }
            ],
        }

        messages = normalize_visible_messages(payload, "conversation")

        self.assertEqual("2026-06-18T15:00:00+08:00", messages[0]["sent_at"])

    def test_missing_table_or_bubble_geometry_stays_unknown(self):
        payload = {
            "rows": [
                {
                    "source_index": 1,
                    "nodes": [
                        {
                            "role": "AXTextArea",
                            "value": "未定位消息",
                            "position": {"x": 120, "y": 0},
                            "size": {"width": 100, "height": 20},
                        }
                    ],
                }
            ],
        }
        messages = normalize_visible_messages(payload, "conversation")
        self.assertEqual(["unknown"], [item["direction"] for item in messages])


if __name__ == "__main__":
    unittest.main()
