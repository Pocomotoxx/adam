import json
import tempfile
import unittest
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlsplit

from adam import arxiv, observer
from adam.core import ROOT, read_json

CONFIG = {"version": "t", "category": "cs.AI", "topics": {"agents": "agent", "world_model": "world model"}}
TODAY = date(2026, 12, 10)


def feed(total, entry=""):
    return (f'<feed xmlns="http://www.w3.org/2005/Atom" xmlns:o="http://a9.com/-/spec/opensearch/1.1/">'
            f"<o:totalResults>{total}</o:totalResults>{entry}</feed>").encode()


def answer(url):
    query = parse_qs(urlsplit(url).query)["search_query"][0]
    return feed(30 if 'abs:"agent"' in query else 5 if 'abs:"world model"' in query else 100)


class CollectionTests(unittest.TestCase):
    def test_only_finished_and_settled_monday_weeks_are_counted(self):
        weeks = arxiv.completed_weeks(TODAY, 3)
        self.assertEqual(weeks, [date(2026, 11, 16), date(2026, 11, 23), date(2026, 11, 30)])
        # On Tuesday the week that ended on Sunday has not settled yet.
        self.assertEqual(arxiv.completed_weeks(date(2026, 12, 8), 1), [date(2026, 11, 23)])
        self.assertEqual(arxiv.completed_weeks(date(2026, 12, 9), 1), [date(2026, 11, 30)])

    def test_the_query_names_category_phrase_and_the_whole_week(self):
        url = arxiv.search_url("cs.AI", "world model", date(2026, 11, 30))
        self.assertEqual(parse_qs(urlsplit(url).query)["search_query"],
                         ['cat:cs.AI AND abs:"world model" AND submittedDate:[202611300000 TO 202612062359]'])

    def test_an_error_feed_or_a_missing_count_is_not_a_number(self):
        self.assertEqual(arxiv.parse_total(feed(7)), 7)
        for body in (feed(1, "<entry><id>https://arxiv.org/api/errors#bad</id></entry>"), feed("x")):
            with self.assertRaises(ValueError):
                arxiv.parse_total(body)

    def test_a_busy_server_is_retried_and_every_request_is_spaced(self):
        waits, outcomes = [], [HTTPError("u", 503, "busy", {}, None), feed(4)]

        def loader(url):
            item = outcomes.pop(0)
            if isinstance(item, Exception):
                raise item
            return item

        self.assertEqual(arxiv.count("u", loader, waits.append), 4)
        self.assertEqual(waits, [arxiv.PAUSE_SECONDS, 30, arxiv.PAUSE_SECONDS])

    def test_backfill_stores_counts_only_and_resumes(self):
        asked = []
        with tempfile.TemporaryDirectory() as folder:
            state = Path(folder)

            def loader(url):
                asked.append(url)
                return answer(url)

            data = arxiv.backfill(state, CONFIG, TODAY, 2, loader, lambda seconds: None, log=lambda text: None)
            self.assertEqual(data["weeks"]["2026-11-30"], {"total": 100, "agents": 30, "world_model": 5})
            self.assertEqual(len(asked), 6)
            arxiv.backfill(state, CONFIG, TODAY, 2, loader, lambda seconds: None, log=lambda text: None)
            self.assertEqual(len(asked), 6)
            with self.assertRaisesRegex(ValueError, "topic list changed"):
                arxiv.load_counts(state / "counts.json", {**CONFIG, "version": "other"})

    def test_an_empty_week_is_not_stored(self):
        with tempfile.TemporaryDirectory() as folder:
            data = arxiv.backfill(Path(folder), CONFIG, TODAY, 1, lambda url: feed(0), lambda seconds: None,
                                  log=lambda text: None)
            self.assertEqual(data["weeks"], {})


class BacktestTests(unittest.TestCase):
    def test_estimates_never_see_a_later_week(self):
        shares = [0.1 + (week % 7) / 100 for week in range(80)]
        changed = shares[:70] + [0.9] * 10
        for horizon in arxiv.HORIZONS:
            before = [row for row in arxiv.cases(shares, horizon) if row["week"] < 70]
            after = [row for row in arxiv.cases(changed, horizon) if row["week"] < 70]
            for name, _ in arxiv.ESTIMATORS:
                self.assertEqual([row[name] for row in before], [row[name] for row in after], name)

    def test_a_steady_rise_is_seen_by_the_trend(self):
        rows = arxiv.cases([0.1 + week / 1000 for week in range(80)], 4)
        self.assertTrue(all(row["outcome"] and row["trend"] == 0.98 for row in rows))

    def test_only_the_latest_unbroken_run_of_weeks_is_used(self):
        row = {"total": 10, "agents": 1, "world_model": 0}
        data = {"weeks": {day: row for day in ("2026-10-05", "2026-11-23", "2026-11-30")}}
        self.assertEqual(arxiv.series(data, CONFIG["topics"])[0], ["2026-11-23", "2026-11-30"])

    def test_the_report_covers_both_horizons_or_says_data_is_short(self):
        start = date(2025, 6, 2)
        data = {"weeks": {(start + timedelta(weeks=week)).isoformat():
                          {"total": 100, "agents": 20 + week % 5, "world_model": 3 + week % 3}
                          for week in range(70)}}
        text = arxiv.render(arxiv.backtest(data, CONFIG), CONFIG)
        self.assertIn("### 1 héttel előre (36 eset", text)
        self.assertIn("### 4 héttel előre (30 eset", text)
        short = {"weeks": dict(list(data["weeks"].items())[:20])}
        self.assertIn("Még nincs elég hét", arxiv.render(arxiv.backtest(short, CONFIG), CONFIG))

    def test_the_committed_topic_list_is_usable(self):
        config = read_json(ROOT / "config" / "arxiv_topics.json")
        self.assertEqual(config["category"], "cs.AI")
        self.assertGreaterEqual(len(config["topics"]), 10)


def long_history():
    start = date(2025, 6, 2)
    return {(start + timedelta(weeks=week)).isoformat():
            {"total": 100, "agents": 20 + week % 5, "world_model": 3 + week % 3} for week in range(70)}


def headline(source, number, title, published="2026-12-08"):
    return {"source_id": source, "url": f"https://x.test/{number}", "title": title,
            "published_from": f"{published}T10:00:00Z" if published else None}


class WeeklyRunTests(unittest.TestCase):
    def test_only_fresh_headlines_are_noted_and_never_their_text(self):
        entries = [headline("openai", 1, "New agents for work"), headline("github", 2, "Billing update"),
                   headline("openai", 3, "Old agent story", "2026-10-01"), headline("openai", 4, "Agent", None)]
        with tempfile.TemporaryDirectory() as folder:
            news = arxiv.collect_news(Path(folder), CONFIG, entries, TODAY)
            self.assertEqual(sorted(item["topics"] for item in news["items"].values()), [[], ["agents"]])
            self.assertNotIn("work", (Path(folder) / "news.json").read_text(encoding="utf-8"))
            again = arxiv.collect_news(Path(folder), CONFIG, entries, TODAY + timedelta(days=1))
            self.assertEqual((len(again["items"]), again["since"]), (2, TODAY.isoformat()))

    def test_estimates_are_recorded_once_and_scored_only_when_the_week_arrives(self):
        weeks = long_history()
        data = {"weeks": dict(list(weeks.items())[:60])}
        now = datetime(2026, 12, 10, tzinfo=UTC)
        with tempfile.TemporaryDirectory() as folder:
            state = Path(folder)
            first = arxiv.record_forecasts(state, data, CONFIG, now)
            (week,) = first
            self.assertEqual(arxiv.forward_scores(first, data), {})
            changed = {"weeks": {**data["weeks"], week: {"total": 100, "agents": 99, "world_model": 0}}}
            self.assertEqual(arxiv.record_forecasts(state, changed, CONFIG, now), first)
            later = {"weeks": dict(list(weeks.items())[:61])}
            scores = arxiv.forward_scores(first, later)
            self.assertEqual((list(scores), scores["1"]["cases"]), (["1"], 2))

    def test_a_run_keeps_news_when_arxiv_is_down_and_feeds_the_weekly_report(self):
        sources = read_json(ROOT / "config" / "settings.json")["sources"]
        now = datetime(2026, 12, 10, tzinfo=UTC)
        rss = (b'<rss version="2.0"><channel><item><title>Agent news</title>'
               b'<link>https://openai.com/index/a</link><pubDate>Tue, 08 Dec 2026 10:00:00 GMT</pubDate>'
               b'</item></channel></rss>')

        def feeds(source):
            if source["id"] == "openai":
                return rss
            raise URLError("offline")

        def down(url):
            raise HTTPError(url, 400, "bad", {}, None)

        with tempfile.TemporaryDirectory() as folder:
            state = Path(folder)
            self.assertFalse(arxiv.run(state, CONFIG, sources, now, down, lambda seconds: None, feeds,
                                       log=lambda text: None))
            self.assertTrue((state / "news.json").is_file())
            self.assertFalse((state / "summary.json").exists())
            counts = {"config": arxiv.identifier(CONFIG), "weeks": long_history()}
            (state / "counts.json").write_text(json.dumps(counts), encoding="utf-8")
            arxiv.run(state, CONFIG, sources, now, down, lambda seconds: None, feeds, log=lambda text: None)
            watch = observer.arxiv_summary(state)
            self.assertEqual((watch["headlines"], watch["topics"][0]["headlines"]), (1, 1))
            text = "\n".join(observer.render_arxiv(watch))
            self.assertIn("## Kutatásfigyelő (arXiv, cs.AI)", text)
            self.assertIn("| agent |", text)
            self.assertIn("még nem zárult le", text)


if __name__ == "__main__":
    unittest.main()
