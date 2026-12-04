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

    def test_avatar_position_overrides_wide_bubble_crossing_center(self):
        # table_x=100, table_width=600 -> center_x=400.
        # Row 1: incoming wide bubble whose center is 415 (> 400!), but avatar is on the left.
        # Row 2: outgoing wide bubble whose center is 385 (< 400!), but avatar is on the right.
        payload = {
            "table_x": 100,
            "table_width": 600,
            "rows": [
                {
                    "source_index": 1,
                    "nodes": [
                        {
                            "role": "AXImage",
                            "position": {"x": 115, "y": 10},
                            "size": {"width": 36, "height": 36},
                        },
                        {
                            "role": "AXTextArea",
                            "value": "一条非常长的对方消息，气泡中点跨过了中线",
                            "position": {"x": 165, "y": 10},
                            "size": {"width": 500, "height": 60},
                        },
                    ],
                },
                {
                    "source_index": 2,
                    "nodes": [
                        {
                            "role": "AXTextArea",
                            "value": "一条非常长的自己发送的消息，气泡中点偏左",
                            "position": {"x": 135, "y": 90},
                            "size": {"width": 500, "height": 60},
                        },
                        {
                            "role": "AXImage",
                            "position": {"x": 650, "y": 90},
                            "size": {"width": 36, "height": 36},
                        },
                    ],
                },
            ],
        }
        messages = normalize_visible_messages(payload, "conversation")
        self.assertEqual(["incoming", "outgoing"], [item["direction"] for item in messages])
        self.assertEqual([0.95, 0.95], [item["confidence"] for item in messages])

    def test_offscreen_bubble_outside_table_bounds_stays_unknown(self):
        payload = {
            "table_x": 300,
            "table_width": 600,
            "rows": [
                {
                    "source_index": 1,
                    "nodes": [
                        {
                            "role": "AXTextArea",
                            "value": "离屏占位坐标消息",
                            "position": {"x": 0, "y": 0},
                            "size": {"width": 120, "height": 20},
                        }
                    ],
                }
            ],
        }
        messages = normalize_visible_messages(payload, "conversation")
        self.assertEqual(["unknown"], [item["direction"] for item in messages])
        self.assertEqual([0.65], [item["confidence"] for item in messages])


if __name__ == "__main__":
    unittest.main()
