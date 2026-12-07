import tempfile
import unittest
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from adam import keno, model
from adam.model import ModelClient, duration_seconds, token_window

SETTINGS = {"max_calls": 10, "max_input_bytes": 5000, "max_output_tokens": 100}
PROMPTS = {"self_check": "Válaszolj."}


class Answer:
    def __init__(self, headers=None):
        self.headers = headers

    def __enter__(self):
        return self

    def __exit__(self, *exceptions):
        pass

    def read(self, size):
        return b'{"choices":[{"finish_reason":"stop","message":{"content":"{\\"answer\\":\\"ok\\"}"}}]}'


def window(remaining, reset="20s"):
    return {"x-ratelimit-remaining-tokens": str(remaining), "x-ratelimit-reset-tokens": reset}


class PacingTests(unittest.TestCase):
    def setUp(self):
        model.TOKEN_WINDOWS.clear()
        self.addCleanup(model.TOKEN_WINDOWS.clear)

    def client(self):
        return ModelClient(SETTINGS, PROMPTS, api_key="test", provider="groq", model="m", runtime=False)

    def test_durations_and_rate_headers_are_read(self):
        for text, seconds in (("7.66s", 7.66), ("1m2.5s", 62.5), ("120ms", 0.12), ("1h", 3600)):
            self.assertAlmostEqual(duration_seconds(text), seconds)
        self.assertIsNone(duration_seconds("soon"))
        self.assertIsNone(duration_seconds(None))
        self.assertEqual(token_window(window(500)), (500, 20.0))
        for bad in (None, {}, {"x-ratelimit-remaining-tokens": "many"}, {"x-ratelimit-remaining-tokens": "5"}):
            self.assertIsNone(token_window(bad))

    def test_the_next_call_waits_when_it_would_not_fit_even_from_another_client(self):
        with patch("adam.model.build_opener") as opener, patch("adam.model.sleep") as sleep:
            opener.return_value.open.side_effect = [Answer(window(50)), Answer(window(9000))]
            self.client().call("self_check", {})
            sleep.assert_not_called()
            self.client().call("self_check", {})  # a second client, as for the second Keno variant
        sleep.assert_called_once()
        self.assertTrue(18 <= sleep.call_args.args[0] <= 22)

    def test_no_wait_with_enough_tokens_no_headers_or_a_far_reset(self):
        for headers in (window(100000), None, window(10, "5m")):
            with self.subTest(headers=headers):
                model.TOKEN_WINDOWS.clear()
                with patch("adam.model.build_opener") as opener, patch("adam.model.sleep") as sleep:
                    opener.return_value.open.side_effect = [Answer(headers), Answer(headers)]
                    client = self.client()
                    client.call("self_check", {})
                    client.call("self_check", {})
                sleep.assert_not_called()

    def test_the_total_waiting_of_one_client_is_capped(self):
        client = self.client()
        client.waited = model.MAX_TOTAL_WAIT - 5
        with patch("adam.model.build_opener") as opener, patch("adam.model.sleep") as sleep:
            opener.return_value.open.side_effect = [Answer(window(10, "30s")), Answer()]
            client.call("self_check", {})
            client.call("self_check", {})
        sleep.assert_not_called()


class FakeClient:
    provider, name, last_usage, last_window = "groq", "openai/gpt-oss-20b", {"total_tokens": 900}, (7000, 8.0)

    def __init__(self, values=None, error=None):
        self.values, self.error = values, error

    def call(self, role, data):
        if self.error:
            raise self.error
        return {"probabilities_bp": self.values}


def archive():
    header = '<table><tr><th>Év</th><th>Hét</th><th>Nap</th><th>Húzásdátum</th><th colspan="20">Számok</th></tr>'
    rows = "".join(
        "<tr>" + "".join(f"<td>{c}</td>" for c in ["2026", "1", "1", f"{date(2026, 11, 1) + timedelta(days=i):%Y.%m.%d}.",
                                                  *range(1, 21)]) + "</tr>" for i in range(35))
    return f"<html><body>{header}{rows}</table></body></html>".encode()


class ProbeTests(unittest.TestCase):
    NOW = datetime(2026, 12, 7, 8, 0, tzinfo=UTC)

    def probe(self, client):
        return keno.probe(archive(), lambda: client, self.NOW)

    def test_a_valid_answer_reports_the_spread_usage_and_window(self):
        result = self.probe(FakeClient([2500] * 80))
        self.assertEqual((result["valid"], result["lowest_bp"], result["highest_bp"], result["draws_counted"]),
                         (True, 2500, 2500, 30))
        self.assertEqual((result["usage"], result["token_window"]), ({"total_tokens": 900}, (7000, 8.0)))

    def test_named_answers_are_read_in_number_order(self):
        named = {f"n{number}": 2400 if number == 80 else 2600 if number == 1 else 2500 for number in range(1, 81)}
        self.assertEqual(keno.probability_list(named)[0], 2600)
        self.assertEqual(keno.probability_list(named)[-1], 2400)
        self.assertEqual(keno.probability_list(dict(reversed(list(named.items())))), keno.probability_list(named))
        self.assertIsNone(keno.probability_list({"n1": 2500}))
        self.assertIsNone(keno.probability_list(None))
        self.assertEqual(len(model.SCHEMAS["keno"]["required"]), 80)

    def test_an_invalid_sum_or_a_provider_error_is_reported(self):
        self.assertEqual(self.probe(FakeClient([2500] * 79 + [2501]))["error"], "sum")
        failed = self.probe(FakeClient(error=RuntimeError("http_400")))
        self.assertEqual((failed["valid"], failed["error"]), (False, "http_400"))

    def test_the_probe_command_writes_no_records(self):
        with tempfile.TemporaryDirectory() as folder:
            self.probe(FakeClient([2500] * 80))
            self.assertEqual(list(Path(folder).rglob("*")), [])
        self.assertNotIn("put(", __import__("inspect").getsource(keno.probe))


if __name__ == "__main__":
    unittest.main()
