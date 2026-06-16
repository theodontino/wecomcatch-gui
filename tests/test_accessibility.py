import unittest

from wecomcatch.accessibility import (
    conversation_candidates,
    conversation_candidates_from_rows,
    resolve_conversation_candidate,
)


class ConversationCandidatesTest(unittest.TestCase):
    def test_extracts_conversation_rows_from_sidebar_table(self):
        payload = {
            "tree": {
                "role": "AXApplication",
                "children": [
                    {
                        "role": "AXTable",
                        "size": {"width": 252, "height": 500},
                        "children": [
                            {
                                "role": "AXRow",
                                "size": {"width": 250, "height": 64},
                                "children": [{
                                    "role": "AXCell",
                                    "children": [
                                        {"role": "AXStaticText", "value": "Project Alpha", "position": {"x": 10, "y": 10}, "children": []},
                                        {"role": "AXStaticText", "value": "Latest preview", "position": {"x": 10, "y": 31}, "children": []},
                                        {"role": "AXStaticText", "value": "10:30", "position": {"x": 200, "y": 31}, "children": []},
                                    ],
                                }],
                            },
                        ],
                    }
                ],
            }
        }

        candidates = conversation_candidates(payload)

        self.assertEqual(1, len(candidates))
        self.assertEqual("Project Alpha", candidates[0]["title"])
        self.assertEqual("Latest preview", candidates[0]["subtitle"])
        self.assertEqual("10:30", candidates[0]["visible_time"])

    def test_ignores_text_outside_list(self):
        payload = {
            "tree": {
                "role": "AXApplication",
                "children": [
                    {"role": "AXStaticText", "title": "Window heading", "children": []}
                ],
            }
        }

        self.assertEqual([], conversation_candidates(payload))

    def test_resolves_unique_title_after_row_reordering(self):
        expected = {"id": "stable-id", "title": "Project Alpha", "subtitle": "old"}
        candidates = [
            {"id": "new-b", "title": "Project Beta", "subtitle": "latest", "row_index": 2},
            {"id": "new-a", "title": "Project Alpha", "subtitle": "new", "row_index": 8},
        ]

        resolved = resolve_conversation_candidate(candidates, expected)

        self.assertEqual(8, resolved["row_index"])

    def test_rejects_ambiguous_duplicate_titles(self):
        expected = {"id": "stable-id", "title": "Project Alpha", "subtitle": "missing"}
        candidates = [
            {"id": "a", "title": "Project Alpha", "subtitle": "one", "row_index": 2},
            {"id": "b", "title": "Project Alpha", "subtitle": "two", "row_index": 8},
        ]

        with self.assertRaisesRegex(RuntimeError, "ambiguous"):
            resolve_conversation_candidate(candidates, expected)

    def test_resolves_duplicate_title_by_exact_candidate_id(self):
        expected = {"id": "b", "title": "Project Alpha", "subtitle": "missing"}
        candidates = [
            {"id": "a", "title": "Project Alpha", "subtitle": "one", "row_index": 2},
            {"id": "b", "title": "Project Alpha", "subtitle": "two", "row_index": 8},
        ]

        resolved = resolve_conversation_candidate(candidates, expected)

        self.assertEqual(8, resolved["row_index"])

    def test_ignores_wechat_badge_when_parsing_preview_and_time(self):
        payload = {
            "rows": [{
                "row_index": 10,
                "selected": True,
                "fields": [
                    {"role": "AXStaticText", "text": "家长 A", "x": 10, "y": 10},
                    {"role": "AXStaticText", "text": "@微信", "x": 10, "y": 30},
                    {"role": "AXStaticText", "text": "好的，我周三处理", "x": 40, "y": 30},
                    {"role": "AXStaticText", "text": "昨天", "x": 200, "y": 30},
                ],
            }]
        }

        candidate = conversation_candidates_from_rows(payload)[0]

        self.assertEqual("好的，我周三处理", candidate["subtitle"])
        self.assertEqual("昨天", candidate["visible_time"])
        self.assertEqual(["@微信"], candidate["account_badges"])
        self.assertTrue(candidate["selected"])


if __name__ == "__main__":
    unittest.main()
