import unittest

from wecomcatch.triage import exact_name_candidates, validate_triage_result


class SemanticTriageTest(unittest.TestCase):
    def setUp(self):
        self.package = {
            "conversation": {"id": "chat-1", "title": "一班家长群"},
            "messages": [
                {"id": "m1", "sender": "老师", "content": "张三明天请假"},
                {"id": "m2", "sender": "家长", "content": "收到"},
            ],
        }

    def test_only_unique_exact_names_are_candidates(self):
        directory = {"students": [
            {"id": "s1", "name": "张三", "studentId": "001", "classId": "c1"},
            {"id": "s2", "name": "李四", "studentId": "002", "classId": "c1"},
        ]}
        result = exact_name_candidates(self.package, directory)
        self.assertEqual(["s1"], [item["id"] for item in result["students"]])
        self.assertEqual([], result["ambiguousNames"])

    def test_duplicate_exact_name_requires_manual_alignment(self):
        directory = {"students": [
            {"id": "s1", "name": "张三", "studentId": "001"},
            {"id": "s2", "name": "张三", "studentId": "002"},
        ]}
        result = exact_name_candidates(self.package, directory)
        self.assertEqual([], result["students"])
        self.assertEqual(["张三"], result["ambiguousNames"])

    def test_model_cannot_invent_students_or_message_ids(self):
        roster = [{"id": "s1", "name": "张三", "studentId": "001"}]
        profile = {"id": "triage", "model": "small"}
        with self.assertRaisesRegex(ValueError, "outside exact-name"):
            validate_triage_result({
                "decision": "student_related", "studentNames": ["李四"],
                "relevantMessageIds": ["m1"], "reasonCodes": [],
            }, self.package, roster, profile)
        with self.assertRaisesRegex(ValueError, "outside the segment"):
            validate_triage_result({
                "decision": "student_related", "studentNames": ["张三"],
                "relevantMessageIds": ["missing"], "reasonCodes": [],
            }, self.package, roster, profile)


if __name__ == "__main__":
    unittest.main()
