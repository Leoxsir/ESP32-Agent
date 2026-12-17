import json
import os
import unittest
from unittest.mock import patch
from forge.providers import RemoteProvider, ProviderError, request_json


class ProviderTests(unittest.TestCase):
    def config(self, protocol):
        return {"protocol": protocol, "base_url": "https://example.com/v1", "model": "account-model", "api_key_env": "FORGE_TEST_KEY"}

    def test_protocol_payloads_and_response_normalization(self):
        cases = [
            ("responses", {"status": "completed", "output": [{"content": [{"type": "output_text", "text": "hello"}]}]}, "/responses"),
            ("anthropic", {"content": [{"type": "text", "text": "hello"}]}, "/messages"),
            ("openai-compatible", {"choices": [{"message": {"content": "hello"}, "finish_reason": "stop"}]}, "/chat/completions")
        ]
        for protocol, response, endpoint in cases:
            with self.subTest(protocol=protocol), patch.dict(os.environ, FORGE_TEST_KEY="test-key"), patch("forge.providers.request_json", return_value=response) as send:
                text, _ = RemoteProvider(self.config(protocol)).complete([{"role": "system", "content": "system"}, {"role": "user", "content": "task"}])
                self.assertEqual(text, "hello")
                args = send.call_args.args
                self.assertTrue(args[0].endswith(endpoint))
                if protocol == "anthropic":
                    self.assertEqual(args[1]["system"], "system")
                    self.assertEqual(args[3]["x-api-key"], "test-key")
                    self.assertEqual(args[2], "")
                elif protocol == "responses":
                    self.assertFalse(args[1]["store"])
                    self.assertIn("input", args[1])
                else:
                    self.assertIn("messages", args[1])

    def test_missing_key_does_not_fall_back_to_mock(self):
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(ProviderError):
                RemoteProvider(self.config("responses")).complete([])

    def test_incomplete_output_is_error(self):
        with patch.dict(os.environ, FORGE_TEST_KEY="key"), patch("forge.providers.request_json", return_value={"status": "incomplete", "output": []}):
            with self.assertRaises(ProviderError):
                RemoteProvider(self.config("responses")).complete([])

    def test_bad_provider_response_is_error(self):
        with patch.dict(os.environ, FORGE_TEST_KEY="key"), patch("forge.providers.request_json", return_value={}):
            with self.assertRaises(ProviderError):
                RemoteProvider(self.config("openai-compatible")).complete([])

    def test_reject_remote_plaintext_key_transport(self):
        with self.assertRaises(ProviderError):
            request_json("http://example.com/v1/messages", {}, "secret")


if __name__ == "__main__":
    unittest.main()
