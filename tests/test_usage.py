import json
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from adam import observer
from adam.__main__ import record_usage
from adam.core import ROOT, Ledger, read_json
from adam.gitops import apply_delta
from adam.model import ModelClient, ModelError, token_counts

NOW = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)
USAGE = {"prompt_tokens": 2000, "completion_tokens": 400,
         "prompt_tokens_details": {"cached_tokens": 500, "cache_write_tokens": 1000}}
PRICES = {"openai/gpt-6-luna": {"input": 0.10, "cached_input": 0.01, "cache_write": 0.125, "output": 0.50}}


class Answer:
    def __init__(self, content, usage=USAGE):
        self.body = {"choices": [{"finish_reason": "stop", "message": {"content": content}}], "usage": usage}

    def __enter__(self):
        return self

    def __exit__(self, *exceptions):
        pass

    def read(self, size):
        return json.dumps(self.body).encode()


class RecordingTests(unittest.TestCase):
    def client(self):
        return ModelClient({"max_calls": 5, "max_input_bytes": 5000, "max_output_tokens": 100},
                           {"self_check": "Válaszolj."}, api_key="test", provider="openai", runtime=False)

    def test_counts_are_read_defensively(self):
        self.assertEqual(token_counts(USAGE), {"prompt_tokens": 2000, "completion_tokens": 400,
                                               "cached_tokens": 500, "cache_write_tokens": 1000})
        self.assertEqual(token_counts(None)["prompt_tokens"], 0)
        self.assertEqual(token_counts({"prompt_tokens": "x", "completion_tokens": -3})["completion_tokens"], 0)
        self.assertEqual(token_counts({"cost": 0.002})["provider_cost_usd"], 0.002)

    def test_every_answered_call_is_counted_even_when_its_text_is_refused(self):
        client = self.client()
        with patch("adam.model.build_opener") as opener:
            opener.return_value.open.side_effect = [Answer('{"answer":"ok"}'), Answer('{"answer":5}')]
            client.call("self_check", {})
            with self.assertRaises(ModelError):
                client.call("self_check", {})
        self.assertEqual([call["role"] for call in client.usage_log], ["self_check", "self_check"])
        self.assertEqual(client.usage_log[1]["prompt_tokens"], 2000)

    def test_a_run_writes_one_publishable_record_and_nothing_without_calls(self):
        client = self.client()
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            ledger = Ledger(root / "state", root / "delta")
            record_usage(ledger, client, NOW)
            self.assertEqual(ledger.records("usage"), [])
            client.usage_log.append({"role": "analyst", **token_counts(USAGE)})
            record_usage(ledger, client, NOW)
            (record,) = ledger.records("usage")
            self.assertEqual((record["provider"], record["model"]), ("openai", "gpt-6-luna"))
            published = Ledger(root / "published")
            apply_delta(published, ledger.output, "analyze", NOW)
            self.assertEqual(published.records("usage"), [record])


def write(state, kind, name, data):
    path = Path(state) / "records" / kind / f"{name}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"id": name, **data}), encoding="utf-8")


class ReportTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.state = Path(directory.name) / "ledger"
        self.keno = Path(directory.name) / "keno"

    def usage_record(self, name, when, model="gpt-6-luna", provider="openai"):
        write(self.state, "usage", name, {"at": when.isoformat(), "provider": provider, "model": model,
                                          "calls": [{"role": "analyst", **token_counts(USAGE)}]})

    def test_the_list_price_separates_fresh_cached_and_written_tokens(self):
        call = token_counts(USAGE)
        expected = (500 * 0.10 + 500 * 0.01 + 1000 * 0.125 + 400 * 0.50) / 1_000_000
        self.assertAlmostEqual(observer.call_cost(call, PRICES["openai/gpt-6-luna"]), expected)
        self.assertEqual(observer.call_cost({**call, "provider_cost_usd": 0.01}, None), 0.01)
        self.assertIsNone(observer.call_cost(call, None))

    def test_news_and_keno_calls_are_summed_inside_the_window_and_unpriced_ones_flagged(self):
        self.usage_record("a", NOW - timedelta(days=1))
        self.usage_record("old", NOW - timedelta(days=30))
        self.usage_record("free", NOW - timedelta(days=2), model="openai/gpt-oss-20b", provider="groq")
        write(self.keno, "keno-forecasts", "k1", {"generated_at": (NOW - timedelta(days=1)).isoformat(),
                                                  "model": {"provider": "openai", "model": "gpt-6-luna"},
                                                  "usage": USAGE})
        summary = observer.usage_summary(self.state, self.keno, NOW - timedelta(days=7), 7, PRICES)
        self.assertEqual([(row["area"], row["calls"]) for row in summary["rows"]],
                         [("Kenó", 1), ("hírek", 1), ("hírek", 1)])
        self.assertEqual(summary["unpriced_calls"], 1)
        self.assertAlmostEqual(summary["monthly_usd"], summary["total_usd"] / 7 * 30, places=3)
        text = "\n".join(observer.render_usage(summary))
        self.assertIn("| hírek | `groq/openai/gpt-oss-20b` | 1 | 2000 | 400 | – |", text)
        self.assertIn("1 hívásnak nincs listaára", text)

    def test_the_report_shows_the_section_only_when_there_were_calls(self):
        self.state.mkdir(parents=True)
        render = lambda: observer.render(observer.summarize(str(self.state), [], "", NOW, 7, 30))
        self.assertNotIn("Tokenhasználat", render())
        self.usage_record("a", NOW - timedelta(days=1))
        self.assertIn("## Tokenhasználat és becsült költség", render())

    def test_keno_scores_appear_with_their_model_and_ignore_superseded_or_late_ones(self):
        write(self.keno, "keno-forecasts", "f-a", {"status": "valid", "model": {"model": "openai/gpt-6-luna"}})
        write(self.keno, "keno-forecasts", "f-b", {"status": "invalid", "model": {"model": "openai/gpt-6-luna"}})
        base = {"date": "2026-12-09", "series": "abcdef0123456789", "live": True, "supersedes": None,
                "brier": 0.1875, "deviation": 0.0, "top10_hits": 3}
        write(self.keno, "keno-evaluations", "old", {**base, "variant": "a", "forecast_id": "f-a", "brier": 0.9})
        write(self.keno, "keno-evaluations", "new", {**base, "variant": "a", "forecast_id": "f-a",
                                                     "supersedes": "old"})
        write(self.keno, "keno-evaluations", "b", {**base, "variant": "b", "forecast_id": "f-b", "brier": 0.1885})
        write(self.keno, "keno-evaluations", "late", {**base, "variant": "a", "forecast_id": "f-a",
                                                      "date": "2026-12-08", "live": False})
        summary = observer.keno_summary(self.keno)
        self.assertEqual([(row["variant"], row["days"], row["brier"]) for row in summary["rows"]],
                         [("a", 1, 0.1875), ("b", 1, 0.1885)])
        self.assertEqual((summary["paired"], round(summary["b_minus_a"], 4), summary["invalid"]), (1, 0.001, 1))
        text = "\n".join(observer.render_keno(summary))
        self.assertIn("| a | `gpt-6-luna` | `abcdef01` | 1 | 0.187500 |", text)

    def test_the_committed_price_list_covers_the_live_model(self):
        self.assertIn("openai/gpt-6-luna", observer.load_prices())
        self.assertEqual(read_json(ROOT / "config" / "prices.json")["models"]["openai/gpt-6-luna"]["output"], 0.50)


if __name__ == "__main__":
    unittest.main()
