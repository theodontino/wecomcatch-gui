import unittest

from wecomcatch.extraction import extract_current_conversation


class ExtractionTest(unittest.TestCase):
    def test_extracts_selected_conversation_messages(self):
        payload = {"tree": {"role": "AXApplication", "children": [
            {"role": "AXTable", "size": {"width": 250, "height": 500}, "children": [
                {"role": "AXRow", "selected": True, "size": {"width": 250, "height": 64}, "children": [
                    {"role": "AXStaticText", "value": "Project Alpha", "position": {"x": 10, "y": 10}, "children": []}
                ]}
            ]},
            {"role": "AXTable", "position": {"x": 300, "y": 100}, "size": {"width": 650, "height": 500}, "children": [
                {"role": "AXRow", "size": {"width": 650, "height": 80}, "children": [
                    {"role": "AXStaticText", "value": "not a timestamp", "position": {"x": 300, "y": 100}, "children": []},
                    {"role": "AXStaticText", "value": "2026-06-15 10:30", "position": {"x": 500, "y": 110}, "children": []},
                    {"role": "AXTextArea", "value": "hello", "position": {"x": 330, "y": 140}, "size": {"width": 100, "height": 20}, "children": []}
                ]}
            ]},
        ]}}

        result = extract_current_conversation(payload, "snapshot.json")

        self.assertEqual("Project Alpha", result["conversation"]["title"])
        self.assertEqual("hello", result["messages"][0]["content"])
        self.assertEqual("incoming", result["messages"][0]["direction"])
        self.assertEqual("2026-06-15T10:30:00+08:00", result["messages"][0]["sent_at"])


if __name__ == "__main__":
    unittest.main()
