import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

from adam.core import ROOT, Ledger, canonical_url, instant, read_json, timestamp
from adam.feeds import parse_feed
from adam.model import public_text
from adam.pipeline import Pipeline, fair_recent, fresh_enough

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
