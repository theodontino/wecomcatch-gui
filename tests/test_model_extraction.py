import json
import unittest
from unittest.mock import Mock, patch

from wecomcatch.model_extraction import (
    run_openai_compatible_extraction,
    run_openai_compatible_summary,
    validate_grounded_evidence,
)


class ModelExtractionTest(unittest.TestCase):
    def test_cloud_disabled_never_attempts_network_or_keychain(self):
        keychain = Mock()
        with patch("wecomcatch.model_extraction.urlopen") as urlopen:
            with self.assertRaisesRegex(RuntimeError, "disabled"):
                run_openai_compatible_extraction(
                    {"cloudModelEnabled": False},
                    [{"id": "message-1", "content": "希望多鼓励"}],
                    acknowledge_external_data=True,
                    keychain=keychain,
                )
        urlopen.assert_not_called()
        keychain.load.assert_not_called()

    def test_accepts_only_exact_grounded_quotes(self):
        messages = [{"id": "message-1", "content": "家长希望老师多鼓励。"}]
        self.assertEqual(
            [{"messageId": "message-1", "quote": "多鼓励"}],
            validate_grounded_evidence(messages, [{"messageId": "message-1", "quote": "多鼓励"}]),
        )
        with self.assertRaisesRegex(ValueError, "does not match"):
            validate_grounded_evidence(
                messages, [{"messageId": "message-1", "quote": "报名新课程"}]
            )

    def test_retries_once_then_returns_grounded_candidate(self):
        keychain = Mock()
        keychain.load.return_value = "test-secret"
        response = Mock()
        response.read.return_value = json.dumps(
            {
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "summary": "家长希望老师多鼓励。",
                                    "confidence": "high",
                                    "evidence": [{"messageId": "M001", "quote": "多鼓励"}],
                                },
                                ensure_ascii=False,
                            )
                        }
                    }
                ],
            },
            ensure_ascii=False,
        ).encode("utf-8")
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        with patch(
            "wecomcatch.model_extraction.urlopen",
            side_effect=[ValueError("invalid first response"), response],
        ) as urlopen:
            result = run_openai_compatible_extraction(
                {
                    "cloudModelEnabled": True,
                    "baseUrl": "https://example.test/v1",
                    "model": "test-model",
                },
                [{"id": "message-1", "content": "家长希望老师多鼓励。"}],
                acknowledge_external_data=True,
                keychain=keychain,
            )
        self.assertEqual("high", result["confidence"])
        self.assertEqual(2, urlopen.call_count)
        first_payload = json.loads(urlopen.call_args_list[0].args[0].data)
        second_payload = json.loads(urlopen.call_args_list[1].args[0].data)
        self.assertEqual(first_payload["response_format"], second_payload["response_format"])
        user_content = first_payload["messages"][1]["content"]
        self.assertIn("[M001]", user_content)
        self.assertNotIn("message-1", user_content)

    def test_incremental_summary_requires_exact_new_message_evidence(self):
        keychain = Mock()
        keychain.load.return_value = "test-secret"
        response = Mock()
        response.read.return_value = json.dumps(
            {
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "summary": "累计：近期学习更主动。",
                                    "deltaSummary": "新增：家长反馈学习更主动。",
                                    "evidence": [{"messageId": "M001", "quote": "学习更主动"}],
                                    "valuableFragments": [],
                                    "candidateActions": [],
                                },
                                ensure_ascii=False,
                            )
                        }
                    }
                ],
            },
            ensure_ascii=False,
        ).encode("utf-8")
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        with patch("wecomcatch.model_extraction.urlopen", return_value=response):
            result = run_openai_compatible_summary(
                {
                    "cloudModelEnabled": True,
                    "baseUrl": "https://example.test/v1",
                    "model": "test-model",
                },
                "此前暂无明确变化。",
                [{"id": "message-2", "content": "家长反馈学习更主动。"}],
                acknowledge_external_data=True,
                keychain=keychain,
            )
        self.assertIn("累计", result["summary"])
        self.assertEqual("message-2", result["evidence"][0]["messageId"])

    def test_incremental_summary_rejects_missing_v2_evidence_arrays(self):
        keychain = Mock()
        keychain.load.return_value = "test-secret"
        response = Mock()
        response.read.return_value = json.dumps(
            {
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "summary": "累计摘要",
                                    "deltaSummary": "新增摘要",
                                    "evidence": [{"messageId": "M001", "quote": "学习"}],
                                }
                            )
                        }
                    }
                ],
            }
        ).encode("utf-8")
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        with patch("wecomcatch.model_extraction.urlopen", return_value=response):
            with self.assertRaisesRegex(RuntimeError, "incremental summary"):
                run_openai_compatible_summary(
                    {
                        "cloudModelEnabled": True,
                        "baseUrl": "https://example.test/v1",
                        "model": "test-model",
                    },
                    "",
                    [{"id": "message-1", "content": "学习"}],
                    acknowledge_external_data=True,
                    keychain=keychain,
                )


if __name__ == "__main__":
    unittest.main()
