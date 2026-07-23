import unittest
from unittest.mock import Mock

from wecomcatch.openai_compat import (
    TRIAGE_SCHEMA,
    authentication_required,
    load_api_secret,
    request_headers,
    structured_payload_variants,
)


class OpenAICompatibilityTest(unittest.TestCase):
    def test_prefers_strict_json_schema_and_disables_reasoning(self):
        variants = structured_payload_variants(
            {"model": "example", "messages": []},
            "wecomcatch_triage",
            TRIAGE_SCHEMA,
        )
        self.assertEqual("json_schema", variants[0]["response_format"]["type"])
        self.assertTrue(variants[0]["response_format"]["json_schema"]["strict"])
        self.assertEqual("none", variants[0]["reasoning_effort"])
        self.assertNotIn("reasoning_effort", variants[1])
        self.assertEqual("json_object", variants[2]["response_format"]["type"])

    def test_auto_reasoning_does_not_send_provider_specific_setting(self):
        variants = structured_payload_variants(
            {"model": "example"}, "triage", TRIAGE_SCHEMA, "auto"
        )
        self.assertEqual(2, len(variants))
        self.assertTrue(all("reasoning_effort" not in item for item in variants))

    def test_loopback_may_run_without_key_but_remote_may_not(self):
        keychain = Mock()
        keychain.load.side_effect = RuntimeError("missing")
        self.assertEqual("", load_api_secret(keychain, "http://127.0.0.1:1234/v1"))
        self.assertFalse(authentication_required("http://localhost:1234/v1"))
        self.assertTrue(authentication_required("https://models.example/v1"))
        self.assertEqual({"Content-Type": "application/json"}, request_headers(""))
        with self.assertRaisesRegex(RuntimeError, "missing"):
            load_api_secret(keychain, "https://models.example/v1")

    def test_authorization_header_is_added_only_when_configured(self):
        self.assertEqual(
            "Bearer secret",
            request_headers("secret")["Authorization"],
        )


if __name__ == "__main__":
    unittest.main()
