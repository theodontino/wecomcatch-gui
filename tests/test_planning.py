import unittest

from wecomcatch.planning import bootstrap_plan


class BootstrapPlanningTest(unittest.TestCase):
    def test_marks_unread_switching_risk(self):
        payload = {"tree": {"role": "AXApplication", "children": [
            {"role": "AXTable", "size": {"width": 250, "height": 500}, "children": [
                {"role": "AXRow", "selected": True, "size": {"width": 250, "height": 64}, "children": [
                    {"role": "AXStaticText", "value": "Project Alpha", "position": {"x": 10, "y": 10}, "children": []},
                    {"role": "AXButton", "title": "2", "position": {"x": 20, "y": 20}, "children": []},
                ]}
            ]},
            {"role": "AXTable", "position": {"x": 300, "y": 100}, "size": {"width": 650, "height": 500}, "children": [
                {"role": "AXRow", "size": {"width": 650, "height": 80}, "children": []}
            ]},
        ]}}

        plan = bootstrap_plan(payload)

        self.assertEqual(1, plan["task_count"])
        self.assertEqual(1, plan["unread_risk_count"])
        self.assertTrue(plan["may_change_read_state"])
        self.assertEqual(0, plan["ignored_count"])


if __name__ == "__main__":
    unittest.main()
