import json
import os
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

from adam.model import ModelClient, ModelError

SETTINGS = {"provider": "openai", "model": "known-openai", "max_calls": 2,
            "max_input_bytes": 1000, "max_output_tokens": 15}
PROMPTS = {"self_check": "Válaszolj."}
ANSWERS = {"answer": "valid", "result_explanation": "verified", "improvement": "retry"}


class Response:
    def __init__(self, payload):
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *exceptions):
        pass

    def read(self, size):
        return json.dumps(self.payload).encode()


def completion(content=None, reason="stop", **fields):
    if content is None:
        content = json.dumps(ANSWERS)
    return Response({"choices": [{"finish_reason": reason, "message": {"content": content, **fields}}]})


class ProvidersTests(unittest.TestCase):
    def test_runtime_routes_credential_payload_and_output_for_each_chat_provider(self):
        expectations = (
            ("groq", "GROQ_API_KEY", "https://api.groq.com/openai/v1/chat/completions", "max_completion_tokens"),
            ("openrouter", "OPENROUTER_API_KEY", "https://openrouter.ai/api/v1/chat/completions", "max_tokens"),
            ("nvidia-nim", "NVIDIA_API_KEY", "https://integrate.api.nvidia.com/v1/chat/completions", "max_tokens"),
        )
        for provider, token_name, endpoint, cap in expectations:
            with (self.subTest(provider=provider),
                  patch.dict(os.environ, {"ADAM_PROVIDER": provider, "ADAM_MODEL": "example/model",
                                          "ADAM_OUTPUT_FORMAT": "", "OPENAI_API_KEY": "other",
                                          token_name: "selected"}),
                  patch("adam.model.build_opener") as opener):
                opener.return_value.open.return_value = completion()
                client = ModelClient(SETTINGS, PROMPTS)
                self.assertEqual(client.call("self_check", {"evidence": 1}), ANSWERS)
                request = opener.return_value.open.call_args.args[0]
                self.assertEqual(request.full_url, endpoint)
                self.assertEqual(request.get_header("Authorization"), "Bearer selected")
                payload = json.loads(request.data)
                self.assertEqual(payload["model"], "example/model")
                self.assertEqual(payload[cap], 15)
                self.assertEqual(json.loads(payload["messages"][1]["content"]), {"evidence": 1})
                if provider == "nvidia-nim":
                    self.assertNotIn("response_format", payload)
                    self.assertIn("additionalProperties", payload["messages"][0]["content"])
                else:
                    self.assertTrue(payload["response_format"]["json_schema"]["strict"])
                if provider == "openrouter":
                    self.assertEqual(payload["provider"], {"require_parameters": True, "data_collection": "deny"})

    def test_json_object_mode_still_rejects_wrong_schema_and_truncated_output(self):
        client = ModelClient(SETTINGS, PROMPTS, api_key="test", provider="groq",
                             output_format="json_object", runtime=False)
        with patch("adam.model.build_opener") as opener:
            opener.return_value.open.side_effect = [completion('{"answer":22}'), completion(reason="length")]
            with self.assertRaisesRegex(ModelError, "invalid_or_unavailable"):
                client.call("self_check", {})
            request = opener.return_value.open.call_args.args[0]
            self.assertEqual(json.loads(request.data)["response_format"], {"type": "json_object"})
            with self.assertRaisesRegex(ModelError, "incomplete_response"):
                client.call("self_check", {})

    def test_rate_limit_pauses_selected_provider_without_retrying_or_failing_over(self):
        client = ModelClient(SETTINGS, PROMPTS, api_key="test", provider="groq", runtime=False)
        with patch("adam.model.build_opener") as opener:
            opener.return_value.open.side_effect = HTTPError(client.endpoint, 429, "limited", {}, None)
            for _ in range(2):
                with self.assertRaisesRegex(ModelError, "http_429"):
                    client.call("self_check", {})
            self.assertEqual(opener.return_value.open.call_count, 1)

    def test_model_and_format_overrides_are_scoped_to_the_configured_route(self):
        with patch.dict(os.environ, {"ADAM_PROVIDER": "nvidia-nim", "ADAM_MODEL": "owner/nim",
                                     "ADAM_OUTPUT_FORMAT": "json_object"}):
            self.assertEqual(ModelClient(SETTINGS, PROMPTS).name, "owner/nim")
            explicit = ModelClient(SETTINGS, PROMPTS, provider="openai")
            self.assertEqual((explicit.name, explicit.output_format), ("known-openai", "json_schema"))
        with self.assertRaisesRegex(ModelError, "Set a valid ADAM_MODEL"):
            ModelClient(SETTINGS, PROMPTS, provider="nvidia-nim", runtime=False)


if __name__ == "__main__":
    unittest.main()
