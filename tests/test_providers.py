import json
import os
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError

from adam.pipeline import evidence_ids
from adam.model import ModelClient, ModelError, alias_ids, public_text, restore_ids

SETTINGS = {"provider": "groq", "model": "known-groq", "max_calls": 2,
            "max_input_bytes": 1000, "max_output_tokens": 15}
PROMPTS = {"self_check": "Válaszolj."}


class Response:
    def __init__(self, payload):
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *exceptions):
        pass

    def read(self, size):
        return json.dumps(self.payload).encode()


def completion(content='{"answer":"valid"}', reason="stop", **fields):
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
                                          "ADAM_OUTPUT_FORMAT": "", "ADAM_API_KEY": "other",
                                          token_name: "selected"}),
                  patch("adam.model.build_opener") as opener):
                opener.return_value.open.return_value = completion()
                client = ModelClient(SETTINGS, PROMPTS)
                self.assertEqual(client.call("self_check", {"evidence": 1}), {"answer": "valid"})
                request = opener.return_value.open.call_args.args[0]
                self.assertEqual(request.full_url, endpoint)
                self.assertEqual(request.get_header("Authorization"), "Bearer selected")
                self.assertEqual(request.get_header("User-agent"), "adam/1.0")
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
            with self.assertRaisesRegex(ModelError, "schema_mismatch"):
                client.call("self_check", {})
            request = opener.return_value.open.call_args.args[0]
            self.assertEqual(json.loads(request.data)["response_format"], {"type": "json_object"})
            with self.assertRaisesRegex(ModelError, "incomplete_response"):
                client.call("self_check", {})

    def test_each_kind_of_failure_has_its_own_code(self):
        class Raw(Response):
            def read(self, size):
                return self.payload

        failures = ((TimeoutError(), "timeout"), (URLError(TimeoutError()), "timeout"),
                    (URLError("refused"), "network_error"), (ConnectionResetError(), "network_error"),
                    (Raw(b"<html>busy</html>"), "invalid_response_body"), (completion("not json"), "invalid_output"))
        for outcome, code in failures:
            client = ModelClient(SETTINGS, PROMPTS, api_key="test", provider="groq", runtime=False)
            with self.subTest(code=code), patch("adam.model.build_opener") as opener:
                opener.return_value.open.side_effect = [outcome]
                with self.assertRaisesRegex(ModelError, f"^{code}$"):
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
            explicit = ModelClient(SETTINGS, PROMPTS, provider="groq")
            self.assertEqual((explicit.name, explicit.output_format), ("known-groq", "json_schema"))
        with self.assertRaisesRegex(ModelError, "Set a valid ADAM_MODEL"):
            ModelClient(SETTINGS, PROMPTS, provider="nvidia-nim", runtime=False)

    def test_custom_endpoint_works_with_any_compatible_server_and_optional_key(self):
        env = {"ADAM_PROVIDER": "custom", "ADAM_MODEL": "local/model", "ADAM_OUTPUT_FORMAT": "",
               "ADAM_BASE_URL": "http://localhost:11434/v1", "ADAM_API_KEY": ""}
        with patch.dict(os.environ, env), patch("adam.model.build_opener") as opener:
            opener.return_value.open.return_value = completion()
            client = ModelClient(SETTINGS, PROMPTS)
            self.assertEqual(client.output_format, "prompt")
            self.assertEqual(client.call("self_check", {}), {"answer": "valid"})
            request = opener.return_value.open.call_args.args[0]
            self.assertEqual(request.full_url, "http://localhost:11434/v1/chat/completions")
            self.assertIsNone(request.get_header("Authorization"))
        with patch.dict(os.environ, {**env, "ADAM_BASE_URL": "https://llm.example.org/api/chat/completions",
                                     "ADAM_API_KEY": "secret"}):
            client = ModelClient(SETTINGS, PROMPTS)
            self.assertEqual(client.endpoint, "https://llm.example.org/api/chat/completions")

    def test_custom_endpoint_rejects_missing_insecure_or_credentialed_urls(self):
        for url in ("", "http://llm.example.org/v1", "ftp://localhost/v1", "https://user:pw@llm.example.org/v1",
                    "https://llm.example.org/v1?key=1", "not a url"):
            with self.subTest(url=url), patch.dict(os.environ, {"ADAM_PROVIDER": "custom", "ADAM_MODEL": "m",
                                                                "ADAM_BASE_URL": url}):
                with self.assertRaisesRegex(ModelError, "ADAM_BASE_URL"):
                    ModelClient(SETTINGS, PROMPTS)

    def test_unknown_provider_is_rejected(self):
        with self.assertRaisesRegex(ModelError, "ADAM_PROVIDER must be one of"):
            ModelClient(SETTINGS, PROMPTS, provider="nonexistent", runtime=False)

    def test_openai_is_one_preset_of_the_same_chat_protocol(self):
        client = ModelClient(SETTINGS, PROMPTS, api_key="k", provider="openai", runtime=False)
        self.assertEqual((client.endpoint, client.key_name, client.name, client.output_format),
                         ("https://api.openai.com/v1/chat/completions", "OPENAI_API_KEY", "gpt-6-luna", "json_schema"))
        body = client.parameters("self_check", "x", "{}", {"type": "object"})
        self.assertEqual((body["max_completion_tokens"], body["reasoning_effort"]), (15, "low"))
        self.assertNotIn("max_tokens", body)
        self.assertNotIn("input", body)  # no Responses API
        older = ModelClient(SETTINGS, PROMPTS, api_key="k", provider="openai", model="gpt-4.1-nano", runtime=False)
        self.assertNotIn("reasoning_effort", older.parameters("self_check", "x", "{}", {"type": "object"}))

    def test_publication_rejection_names_the_reason_without_echoing_the_text(self):
        for text, reason in (("", "empty"), ("a" * 10, "too_long"), ("see https://x.example", "url"),
                             ("<b>x</b>", "html"), ("token gsk_abcdefghijklmnop", "key_pattern")):
            with self.subTest(reason=reason), self.assertRaises(ValueError) as caught:
                public_text(text, 5 if reason == "too_long" else 900)
            self.assertIn(reason, str(caught.exception))
            self.assertNotIn("example", str(caught.exception))
            self.assertNotIn("abcdefgh", str(caught.exception))

    def test_evidence_rejection_reports_counts_without_echoing_ids(self):
        with self.assertRaisesRegex(ValueError, "empty list"):
            evidence_ids([], {"a"})
        with self.assertRaises(ValueError) as caught:
            evidence_ids(["a", "secret-id"], {"a", "b", "c"})
        message = str(caught.exception)
        self.assertIn("1 of 2 ids unknown, 3 permitted, unknown id lengths [9]", message)
        self.assertNotIn("secret", message)
        self.assertEqual(evidence_ids(["a", "a"], {"a"}), ["a"])

    def test_long_ids_become_short_aliases_and_are_restored(self):
        first, second = "a" * 32, "b" * 32
        payload, mapping = alias_ids(f'{{"x": "{first}", "y": ["{second}", "{first}"]}}')
        self.assertEqual(payload, '{"x": "ev1", "y": ["ev2", "ev1"]}')
        self.assertEqual(restore_ids({"ids": ["ev2"], "text": "see ev1 and ev9"}, mapping),
                         {"ids": [second], "text": f"see {first} and ev9"})
        taken, mapping = alias_ids(f"ev1 {first}")
        self.assertEqual((taken, mapping), ("ev1 ev2", {"ev2": first}))

    def test_model_sees_aliases_but_the_pipeline_gets_the_real_ids(self):
        real = "0123456789abcdef" * 2
        settings = {**SETTINGS, "max_input_bytes": 5000}
        answer = {"conclusion": "Rendben ev1.", "uncertainty": "Nincs.", "evidence_ids": ["ev1"]}
        client = ModelClient(settings, {"analyst": "Elemezz."}, api_key="test", provider="groq", runtime=False)
        with patch("adam.model.build_opener") as opener:
            opener.return_value.open.return_value = completion(json.dumps(answer))
            value = client.call("analyst", {"observations": [{"id": real}]})
            sent = json.loads(opener.return_value.open.call_args.args[0].data)
        self.assertNotIn(real, json.dumps(sent))
        self.assertIn('"id": "ev1"', sent["messages"][1]["content"])
        self.assertIn("ev<szám>", sent["messages"][0]["content"])
        self.assertEqual(value["evidence_ids"], [real])
        self.assertEqual(value["conclusion"], f"Rendben {real}.")


if __name__ == "__main__":
    unittest.main()
