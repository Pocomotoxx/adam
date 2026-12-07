import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

from adam.core import ROOT, Ledger, canonical_url, instant, read_json, timestamp
from adam.feeds import parse_feed
from adam.model import SCHEMAS, ModelClient, ModelError, public_text
from adam.pipeline import Pipeline, fair_recent, fresh_enough, prior_context

NOW = instant("2026-12-03T12:00:00Z")
SETTINGS = read_json(ROOT / "config" / "settings.json")
SOURCES = {source["id"]: source for source in SETTINGS["sources"]}


def entry(source, number, hours_ago):
    published = timestamp(NOW - timedelta(hours=hours_ago))
    return {"id": f"{source}-{number}", "source_id": source, "published_from": published,
            "title": f"Cím {number}", "topic": "technology"}


class PressSourceTests(unittest.TestCase):
    def test_the_press_sources_are_observation_only_and_github_follows_its_move(self):
        for name in ("arstechnica", "ieee-spectrum"):
            self.assertEqual((SOURCES[name]["press"], SOURCES[name]["markers"]), (True, []))
        for url in ("https://github.blog/changelog/x", "https://blog.github.com/changelog/x"):
            self.assertTrue(canonical_url(url, SOURCES["github"]["hosts"]))
        with self.assertRaises(ValueError):
            canonical_url("https://evil.example/changelog", SOURCES["github"]["hosts"])

    def test_a_prolific_source_cannot_crowd_out_the_others(self):
        busy = [entry("arstechnica", index, index) for index in range(20)]
        quiet = [entry("github", index, 100 + index) for index in range(3)]
        chosen = fair_recent(busy + quiet)
        self.assertEqual(len(chosen), 8)
        self.assertEqual(sum(item["source_id"] == "github" for item in chosen), 3)
        self.assertEqual([item["id"] for item in chosen if item["source_id"] == "arstechnica"],
                         [f"arstechnica-{index}" for index in range(5)])

    def test_a_single_source_behaves_as_before(self):
        rows = [entry("github", index, index) for index in range(12)]
        self.assertEqual([item["id"] for item in fair_recent(reversed(rows))], [f"github-{i}" for i in range(8)])

    def test_old_press_articles_do_not_count_but_official_items_are_not_filtered(self):
        old = entry("ieee-spectrum", 1, 24 * 400)
        self.assertFalse(fresh_enough(old, SOURCES["ieee-spectrum"], NOW))
        self.assertTrue(fresh_enough(entry("ieee-spectrum", 2, 24), SOURCES["ieee-spectrum"], NOW))
        self.assertTrue(fresh_enough({**old, "source_id": "dwp", "published_from": None}, SOURCES["dwp"], NOW))
        self.assertFalse(fresh_enough({**old, "published_from": None}, SOURCES["arstechnica"], NOW))

    def test_only_the_headline_and_link_of_a_press_article_are_kept(self):
        body = (b'<rss version="2.0"><channel><item><title>Headline</title><link>https://spectrum.ieee.org/a</link>'
                b'<description>The whole article text</description>'
                b'<pubDate>Wed, 02 Dec 2026 10:00:00 GMT</pubDate></item></channel></rss>')
        (item,) = parse_feed(body, SOURCES["ieee-spectrum"], NOW)
        self.assertEqual((item["title"], item["excerpt"]), ("Headline", ""))

    def test_a_forecast_needs_official_evidence_not_just_press(self):
        with tempfile.TemporaryDirectory() as folder:
            pipeline = Pipeline(Ledger(Path(folder)), {"sources": SETTINGS["sources"], "datasets": []},
                                {"version": "test"}, None, [])
            press = {**entry("arstechnica", 1, 1), "title": "Something unrelated"}
            result = {"abstain": False, "source_id": "github", "subject": "Project Horizon", "marker": "released",
                      "evidence_ids": [press["id"]]}
            status = pipeline.issue_forecast(result, "technology", NOW, {press["id"]: press}, {press["id"]},
                                             {}, "analysis")
            self.assertEqual(status, "missing_feed_evidence")
            rejected = {**result, "source_id": "arstechnica"}
            self.assertEqual(pipeline.issue_forecast(rejected, "technology", NOW, {press["id"]: press},
                                                     {press["id"]}, {}, "analysis"), "invalid_event")

    def test_a_forecast_subject_must_be_wording_the_source_uses_in_a_title(self):
        with tempfile.TemporaryDirectory() as folder:
            pipeline = Pipeline(Ledger(Path(folder)), {"sources": SETTINGS["sources"], "datasets": []},
                                {"version": "test"}, None, [])
            official = {**entry("github", 1, 1), "title": "Copilot code review in public preview"}
            press = {**entry("arstechnica", 2, 1), "title": "Project Horizon rumours"}
            entries = {item["id"]: item for item in (official, press)}
            base = {"abstain": False, "source_id": "github", "marker": "released", "evidence_ids": [official["id"]]}
            # Translated, taken from another source's title, or longer than six words.
            for subject in ("kódellenőrzés számlázása", "Project Horizon",
                            "Copilot code review in public preview for everyone"):
                with self.subTest(subject=subject):
                    self.assertEqual(pipeline.issue_forecast(
                        {**base, "subject": subject}, "technology", NOW, entries, {official["id"]}, {}, "analysis"),
                        "unmatchable_subject")


class ModelInputTests(unittest.TestCase):
    def test_earlier_analyses_reach_the_model_as_text_without_uncitable_ids_or_stored_extras(self):
        identifier = "0123456789abcdef" * 2
        stored = {"slot": "2026-12-01", "conclusion": f"Lásd {identifier}.", "uncertainty": "Nincs.",
                  "evidence_ids": [identifier], "deterministic_changes": {"big": [1] * 500},
                  "forecast_status": identifier, "claim_check": {}}
        (shown,) = prior_context([stored])
        self.assertEqual(shown, {"slot": "2026-12-01", "conclusion": "Lásd (korábbi hivatkozás).",
                                 "uncertainty": "Nincs."})

    def test_gpt_oss_on_groq_thinks_less_and_nothing_else_changes(self):
        settings = {"max_output_tokens": 15}
        schema = SCHEMAS["self_check"]
        oss = ModelClient(settings, {}, provider="groq", model="openai/gpt-oss-20b", runtime=False)
        self.assertEqual(oss.parameters("self_check", "x", "{}", schema)["reasoning_effort"], "low")
        for provider, model in (("groq", "other/model"), ("openrouter", "openai/gpt-oss-20b")):
            client = ModelClient(settings, {}, provider=provider, model=model, runtime=False)
            self.assertNotIn("reasoning_effort", client.parameters("self_check", "x", "{}", schema))


class RateLimitRetryTests(unittest.TestCase):
    def client(self, max_calls=5):
        return ModelClient({"max_calls": max_calls, "max_input_bytes": 5000, "max_output_tokens": 15},
                           {"self_check": "Válaszolj."}, api_key="test", provider="groq", model="m", runtime=False)

    def limited(self, retry_after):
        headers = {} if retry_after is None else {"Retry-After": retry_after}
        return HTTPError("https://api.groq.com", 429, "limited", headers, None)

    def answer(self):
        class Response:
            def __enter__(self):
                return self

            def __exit__(self, *exceptions):
                pass

            def read(self, size):
                return b'{"choices":[{"finish_reason":"stop","message":{"content":"{\\"answer\\":\\"ok\\"}"}}]}'
        return Response()

    def test_a_short_retry_after_waits_once_and_then_succeeds(self):
        client = self.client()
        with patch("adam.model.build_opener") as opener, patch("adam.model.sleep") as sleep:
            opener.return_value.open.side_effect = [self.limited("7"), self.answer()]
            self.assertEqual(client.call("self_check", {}), {"answer": "ok"})
        sleep.assert_called_once_with(8.0)
        self.assertEqual((client.calls, client.paused_reason), (2, None))

    def test_long_missing_or_repeated_limits_pause_the_provider(self):
        for retry_after, attempts in (("600", 1), (None, 1), ("soon", 1), ("3", 2)):
            with self.subTest(retry_after=retry_after):
                client = self.client()
                with patch("adam.model.build_opener") as opener, patch("adam.model.sleep"):
                    opener.return_value.open.side_effect = [self.limited(retry_after), self.limited(retry_after)]
                    with self.assertRaisesRegex(ModelError, "http_429"):
                        client.call("self_check", {})
                    self.assertEqual(opener.return_value.open.call_count, attempts)
                self.assertEqual(client.paused_reason, "http_429")

    def test_the_call_budget_also_covers_the_retry(self):
        client = self.client(max_calls=1)
        with patch("adam.model.build_opener") as opener, patch("adam.model.sleep") as sleep:
            opener.return_value.open.side_effect = [self.limited("1"), self.answer()]
            with self.assertRaisesRegex(ModelError, "http_429"):
                client.call("self_check", {})
        sleep.assert_not_called()


class PublicationLengthTests(unittest.TestCase):
    def test_restored_ids_count_as_short_references_but_the_stored_text_stays_bounded(self):
        identifier = "0123456789abcdef" * 2
        text = ("a" * 850) + " " + " ".join([identifier] * 7)  # about 850 + 7 ids
        self.assertGreater(len(text), 900)
        self.assertEqual(public_text(text, 900), text)
        with self.assertRaisesRegex(ValueError, "too_long 951>900"):
            public_text("a" * 951, 900)
        with self.assertRaisesRegex(ValueError, "with ids"):
            public_text(" ".join([identifier] * 70), 900)
        with self.assertRaisesRegex(ValueError, "url"):
            public_text(f"{identifier} https://x.example", 900)


if __name__ == "__main__":
    unittest.main()
