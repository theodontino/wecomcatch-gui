import json
import socket
import unittest
from unittest.mock import Mock, patch

from wecomcatch.feedback_triage import (
    feedback_preference_question_answer_pairs,
    is_grounded_feedback_preference_answer,
)
from wecomcatch.triage import (
    TriageSystemError,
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

    def test_preference_exchange_uses_explicit_question_and_next_incoming_reply(self):
        package = {
            "messages": [
                {"id": "q1", "direction": "outgoing", "content": "反馈希望详细还是简短？"},
                {"id": "note", "direction": "outgoing", "content": "您有空再回复。"},
                {"id": "a1", "direction": "incoming", "content": "按照孩子情况说明就好。"},
                {"id": "later", "direction": "incoming", "content": "收到。"},
            ]
        }
        self.assertEqual([("q1", "a1")], feedback_preference_question_answer_pairs(package))

    def test_preference_exchange_rejects_unanchored_reply(self):
        package = {"messages": [
            {"id": "q1", "direction": "outgoing", "content": "下周一还是周二上课？"},
            {"id": "a1", "direction": "incoming", "content": "都可以。"},
        ]}
        self.assertEqual([], feedback_preference_question_answer_pairs(package))

    def test_contextual_preference_answer_gate_rejects_ack_and_unrelated_reply(self):
        question = {"content": "能接受电话吗？反馈要详细还是简短？语音还是文字？"}
        for content in ["收到，老师辛苦了！", "这个作业孩子不是很明白", question["content"]]:
            self.assertFalse(is_grounded_feedback_preference_answer(question, {"content": content}))

    def test_contextual_preference_answer_gate_accepts_flexible_and_numbered_reply(self):
        question = {"content": "能接受电话吗？反馈要详细还是简短？语音还是文字？"}
        for content in [
            "我都可以，看老师方便",
            "1:可以 2:详细的反馈 3:文字",
            "有情况随时通过微信或电话反馈",
        ]:
            self.assertTrue(is_grounded_feedback_preference_answer(question, {"content": content}))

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
            "relevantMessageIds": ["m1"], "reasonCodes": [
                "feedback_category_learning_difficulty",
                "feedback_priority_medium",
            ],
        }, self.package, roster, profile)
        self.assertEqual([], unmatched["studentNames"])
        self.assertIn("name_not_in_directory", unmatched["reasonCodes"])
        with self.assertRaisesRegex(ValueError, "outside the segment"):
            validate_triage_result({
                "decision": "student_related", "studentNames": ["张三"],
                "relevantMessageIds": ["missing"], "reasonCodes": [
                    "feedback_category_learning_difficulty",
                    "feedback_priority_medium",
                ],
            }, self.package, roster, profile)

    def test_student_related_requires_feedback_value_and_priority(self):
        roster = [{"id": "s1", "name": "张三", "studentId": "001"}]
        profile = {"id": "triage", "model": "small"}
        with self.assertRaisesRegex(ValueError, "feedback category and priority"):
            validate_triage_result({
                "decision": "student_related",
                "studentNames": ["张三"],
                "relevantMessageIds": ["m1"],
                "reasonCodes": ["student_attendance", "ordinary_leave_only"],
            }, self.package, roster, profile)
        result = validate_triage_result({
            "decision": "student_related",
            "studentNames": ["张三"],
            "relevantMessageIds": ["m1"],
            "reasonCodes": [
                "feedback_category_learning_confidence",
                "feedback_priority_high",
            ],
        }, self.package, roster, profile)
        self.assertEqual({
            "relevant": True,
            "category": "learning-confidence",
            "priority": "high",
        }, result["feedbackUse"])

    def test_explicit_incoming_preference_answer_cannot_be_archived_as_low_value(self):
        package = {
            "conversation": {"id": "chat-1", "title": "张三家长"},
            "messages": [
                {
                    "id": "question",
                    "direction": "outgoing",
                    "sender": "老师",
                    "content": "您倾向于语音反馈还是文字反馈？",
                },
                {
                    "id": "answer",
                    "direction": "incoming",
                    "sender": "家长",
                    "content": "可以微信电话，简短文字反馈即可。",
                },
            ],
        }
        roster = [{"id": "s1", "name": "张三", "studentId": "001"}]
        result = validate_triage_result({
            "decision": "low_value",
            "studentNames": [],
            "relevantMessageIds": ["answer"],
            "reasonCodes": ["generic_acknowledgement"],
        }, package, roster, {"id": "triage", "model": "small"})

        self.assertEqual("student_related", result["decision"])
        self.assertEqual(["张三"], result["studentNames"])
        self.assertEqual(["answer"], result["relevantMessageIds"])
        self.assertEqual({
            "relevant": True,
            "category": "feedback-preference",
            "priority": "medium",
        }, result["feedbackUse"])

    def test_preference_question_and_learning_observation_do_not_trigger_guard(self):
        roster = [{"id": "s1", "name": "张三", "studentId": "001"}]
        for content, direction in [
            ("您倾向于语音反馈还是文字反馈？", "outgoing"),
            ("我观察到孩子今天上课很专注。", "incoming"),
            ("简短文字反馈即可。", "unknown"),
        ]:
            package = {
                "conversation": {"id": "chat-1", "title": "张三家长"},
                "messages": [{
                    "id": "message-1",
                    "direction": direction,
                    "sender": "合成发送者",
                    "content": content,
                }],
            }
            result = validate_triage_result({
                "decision": "low_value",
                "studentNames": [],
                "relevantMessageIds": ["message-1"],
                "reasonCodes": ["generic_acknowledgement"],
            }, package, roster, {"id": "triage", "model": "small"})
            self.assertEqual("low_value", result["decision"])

    def test_terse_answer_only_uses_preceding_feedback_preference_question(self):
        roster = [{"id": "s1", "name": "张三", "studentId": "001"}]
        for question, expected in [
            ("反馈希望详细一点还是简短一点？", "student_related"),
            ("下周一还是周二上课？", "low_value"),
        ]:
            package = {
                "conversation": {"id": "chat-1", "title": "张三家长"},
                "messages": [
                    {
                        "id": "question",
                        "direction": "outgoing",
                        "sender": "老师",
                        "content": question,
                    },
                    {
                        "id": "answer",
                        "direction": "incoming",
                        "sender": "家长",
                        "content": "都可以。",
                    },
                ],
            }
            result = validate_triage_result({
                "decision": "low_value",
                "studentNames": [],
                "relevantMessageIds": ["answer"],
                "reasonCodes": ["generic_acknowledgement"],
            }, package, roster, {"id": "triage", "model": "small"})
            self.assertEqual(expected, result["decision"])
            if expected == "student_related":
                self.assertEqual(["answer"], result["relevantMessageIds"])

    def test_network_timeout_does_not_repeat_every_format_fallback(self):
        profile = {
            "id": "triage", "enabled": True,
            "baseUrl": "http://127.0.0.1:1234/v1", "model": "small",
            "timeoutSeconds": 5,
        }
        with patch("wecomcatch.triage.ModelKeychain.load", return_value="secret"), \
             patch("wecomcatch.triage.urlopen", side_effect=socket.timeout) as urlopen:
            with self.assertRaises(TriageSystemError) as raised:
                run_semantic_triage(profile, self.package, [])
        self.assertEqual(1, urlopen.call_count)
        self.assertEqual("model_timeout", raised.exception.code)
        self.assertTrue(raised.exception.retryable)

    def test_local_failure_uses_one_configured_cloud_fallback(self):
        profile = {
            "id": "local", "enabled": True, "location": "local",
            "baseUrl": "http://127.0.0.1:1234/v1", "model": "local-model",
            "timeoutSeconds": 5,
        }
        cloud = {
            "id": "cloud", "enabled": True, "location": "cloud",
            "baseUrl": "https://example.invalid/v1", "model": "cloud-model",
            "timeoutSeconds": 5,
        }
        valid = Mock()
        valid.read.return_value = json.dumps({
            "choices": [{"message": {"content": json.dumps({
                "decision": "low_value", "studentNames": [],
                "relevantMessageIds": ["M001"],
                "reasonCodes": ["generic_acknowledgement"],
            })}}],
        }).encode()
        valid.__enter__ = Mock(return_value=valid)
        valid.__exit__ = Mock(return_value=False)
        with patch("wecomcatch.triage.ModelKeychain.load", return_value="secret"), \
             patch("wecomcatch.triage.urlopen", side_effect=[socket.timeout, valid]) as urlopen:
            result = run_semantic_triage(
                profile,
                self.package,
                [],
                fallback_profiles=[profile, cloud],
            )
        self.assertEqual("low_value", result["decision"])
        self.assertEqual("cloud", result["modelProfileId"])
        self.assertEqual(2, urlopen.call_count)

    def test_invalid_structured_result_retries_same_format_with_correction(self):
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
                "relevantMessageIds": ["M002"],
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
        self.assertEqual(["m2"], result["relevantMessageIds"])
        self.assertNotEqual(first_payload["messages"], second_payload["messages"])
        self.assertIn("M001", first_payload["messages"][1]["content"])
        self.assertNotIn('"id": "m1"', first_payload["messages"][1]["content"])

    def test_valid_business_uncertain_is_not_a_system_failure(self):
        profile = {
            "id": "triage",
            "enabled": True,
            "baseUrl": "http://127.0.0.1:1234/v1",
            "model": "small",
        }
        response = Mock()
        response.read.return_value = json.dumps({
            "choices": [{"message": {"content": json.dumps({
                "decision": "uncertain",
                "studentNames": [],
                "relevantMessageIds": [],
                "reasonCodes": ["ambiguous_context"],
            })}}],
        }).encode()
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        with patch("wecomcatch.triage.urlopen", return_value=response):
            result = run_semantic_triage(profile, self.package, [])

        self.assertEqual("uncertain", result["decision"])
        self.assertEqual(["ambiguous_context"], result["reasonCodes"])

    def test_repeated_unknown_reference_becomes_typed_system_error(self):
        profile = {
            "id": "triage",
            "enabled": True,
            "baseUrl": "http://127.0.0.1:1234/v1",
            "model": "small",
        }

        def invalid_response():
            response = Mock()
            response.read.return_value = json.dumps({
                "choices": [{"message": {"content": json.dumps({
                    "decision": "student_related",
                    "studentNames": [],
                    "relevantMessageIds": ["M999"],
                    "reasonCodes": [
                        "feedback_category_learning_progress",
                        "feedback_priority_medium",
                    ],
                })}}],
            }).encode()
            response.__enter__ = Mock(return_value=response)
            response.__exit__ = Mock(return_value=False)
            return response

        with patch(
            "wecomcatch.triage.urlopen",
            side_effect=[invalid_response(), invalid_response()],
        ):
            with self.assertRaises(TriageSystemError) as raised:
                run_semantic_triage(profile, self.package, [])

        self.assertEqual("model_invalid_message_reference", raised.exception.code)


if __name__ == "__main__":
    unittest.main()
