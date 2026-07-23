import socket
import json
import unittest
from unittest.mock import Mock, patch

from wecomcatch.triage import (
    exact_name_candidates,
    roster_whitelist_gate,
    run_semantic_triage,
    validate_triage_result,
)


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

    def test_non_roster_segment_is_archived_without_model(self):
        result = roster_whitelist_gate(
            self.package,
            {"students": [], "ambiguousNames": []},
        )
        self.assertEqual("low_value", result["decision"])
        self.assertEqual(["not_in_current_roster"], result["reasonCodes"])
        self.assertTrue(result["archiveByRosterWhitelist"])
        self.assertIsNone(roster_whitelist_gate(
            self.package,
            {"students": [], "ambiguousNames": ["张三"]},
        ))

    def test_model_cannot_invent_students_or_message_ids(self):
        roster = [{"id": "s1", "name": "张三", "studentId": "001"}]
        profile = {"id": "triage", "model": "small"}
        unmatched = validate_triage_result({
            "decision": "student_related", "studentNames": ["李四"],
            "relevantMessageIds": ["m1"], "reasonCodes": [],
        }, self.package, roster, profile)
        self.assertEqual([], unmatched["studentNames"])
        self.assertIn("name_not_in_directory", unmatched["reasonCodes"])
        with self.assertRaisesRegex(ValueError, "outside the segment"):
            validate_triage_result({
                "decision": "student_related", "studentNames": ["张三"],
                "relevantMessageIds": ["missing"], "reasonCodes": [],
            }, self.package, roster, profile)

    def test_network_timeout_does_not_repeat_every_format_fallback(self):
        profile = {
            "id": "triage", "enabled": True,
            "baseUrl": "http://127.0.0.1:1234/v1", "model": "small",
            "timeoutSeconds": 5,
        }
        with patch("wecomcatch.triage.ModelKeychain.load", return_value="secret"), \
             patch("wecomcatch.triage.urlopen", side_effect=socket.timeout) as urlopen:
            result = run_semantic_triage(profile, self.package, [])
        self.assertEqual(1, urlopen.call_count)
        self.assertEqual(["model_failed:timeout"], result["reasonCodes"])

    def test_invalid_structured_result_retries_same_format(self):
        profile = {
            "id": "triage", "enabled": True,
            "baseUrl": "http://127.0.0.1:1234/v1", "model": "small",
            "timeoutSeconds": 5,
        }
        invalid = Mock()
        invalid.read.return_value = json.dumps({
            "choices": [{"message": {"content": json.dumps({
                "decision": "student_related", "studentNames": [],
                "relevantMessageIds": [], "reasonCodes": ["ambiguous_context"],
            })}}],
        }).encode()
        invalid.__enter__ = Mock(return_value=invalid)
        invalid.__exit__ = Mock(return_value=False)
        valid = Mock()
        valid.read.return_value = json.dumps({
            "choices": [{"message": {"content": json.dumps({
                "decision": "low_value", "studentNames": [],
                "relevantMessageIds": ["m2"],
                "reasonCodes": ["generic_acknowledgement"],
            })}}],
        }).encode()
        valid.__enter__ = Mock(return_value=valid)
        valid.__exit__ = Mock(return_value=False)
        with patch("wecomcatch.triage.ModelKeychain.load", return_value="secret"), \
             patch(
                 "wecomcatch.triage.urlopen", side_effect=[invalid, valid]
             ) as urlopen:
            result = run_semantic_triage(profile, self.package, [])
        self.assertEqual("low_value", result["decision"])
        first_payload = json.loads(urlopen.call_args_list[0].args[0].data)
        second_payload = json.loads(urlopen.call_args_list[1].args[0].data)
        self.assertEqual(
            first_payload["response_format"], second_payload["response_format"]
        )


if __name__ == "__main__":
    unittest.main()
