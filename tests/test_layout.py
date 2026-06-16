import unittest

from wecomcatch.layout import analyze_layout


class LayoutAnalysisTest(unittest.TestCase):
    def test_detects_composer_as_prohibited_zone(self):
        payload = {"application": "WeCom", "tree": {"role": "AXApplication", "children": [
            {"role": "AXTable", "size": {"width": 250, "height": 500}, "children": [
                {"role": "AXRow", "selected": True, "size": {"width": 250, "height": 64}, "children": []}
            ]},
            {"role": "AXTable", "position": {"x": 300, "y": 100}, "size": {"width": 650, "height": 500}, "children": [
                {"role": "AXRow", "size": {"width": 650, "height": 80}, "children": []}
            ]},
            {"role": "AXTextArea", "focused": True, "position": {"x": 300, "y": 620}, "size": {"width": 650, "height": 90}, "children": []},
        ]}}

        report = analyze_layout(payload)

        self.assertEqual(0, report["selected_conversation_row"])
        self.assertTrue(report["composer_focused"])
        self.assertFalse(report["outbound_input_permitted"])


if __name__ == "__main__":
    unittest.main()
