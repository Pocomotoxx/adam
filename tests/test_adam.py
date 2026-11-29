import json
import os
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch
from xml.sax.saxutils import escape

from adam.core import (
    ROOT,
    SELF_CHECK_QUESTIONS,
    Ledger,
    daily_slot,
    instant,
    read_json,
    timestamp,
)
from adam.evaluation import current_evaluations, scorecard
from adam.feeds import govuk_publication, parse_feed, read_sources
from adam.gitops import apply_delta, git, publish, snapshot
from adam.learning import benchmark, verified_cases
from adam.model import ModelClient, ModelError, probabilities
from adam.pipeline import Pipeline
from adam.report import report

START = instant("2030-01-01T06:23:00Z")
SITE = "https://github.blog"
PROMPTS = read_json(ROOT / "config" / "prompts.json")


def rss(items):
    body = "".join(
        f"<item><title>{escape(title)}</title><link>{SITE}/{path}</link>"
        f"<pubDate>{when}</pubDate><description>Független tesztadat</description></item>"
        for title, path, when in items
    )
    return f'<?xml version="1.0" encoding="UTF-8"?><rss><channel>{body}</channel></rss>'.encode()


def forecast_probabilities(values):
    return {f"day_{day}": value for day, value in zip((3, 5, 10, 20), values, strict=True)}


class FakeModel:
    name = "test-model"
    provider = "openai"
    output_format = "json_schema"

    def __init__(self, broken=False):
        self.broken = broken
        self.roles = []

    def call(self, role, data):
        self.roles.append(role)
        if self.broken:
            raise ModelError("simulated_outage")
        if role == "self_check":
            assert tuple(data["questions"].values()) == (
                "Ki vagyok én?", "Miért ezt az eredményt kaptam meg?",
                "Miben kell változnom, hogy holnap jobb legyek?",
            )
            return {"answer": "Az ADAM vagyok.",
                    "result_explanation": "Az eredményt a hivatalos közlések alapján állapítottam meg.",
                    "improvement": "A következő futásban ellenőrzöm a bizonyítékok dátumát."}
        if role == "analyst":
            return {"conclusion": "A fejlesztési tervek pontosabbá váltak.",
                    "uncertainty": "A tényleges megjelenés ideje bizonytalan.",
                    "evidence_ids": [data["observations"][0]["id"]]}
        if role == "forecaster":
            return {"abstain": False, "source_id": "github", "subject": "Project Horizon",
                    "marker": "released", "probabilities": forecast_probabilities([0.2, 0.4, 0.6, 0.8]),
                    "rationale": "A fejlesztő előkészületei dokumentáltak.",
                    "counterargument": "A kiadás a tesztelés során elakadhat.",
                    "evidence_ids": data["analysis"]["evidence_ids"]}
        if role == "critic":
            return {"accept": True, "reason": "A közzététel cím alapján ellenőrizhető."}
        if role == "reviewer":
            return {"finding": "A rövid időtáv bizonytalan volt.",
                    "possible_cause": "A kiadás feltételeiről kevés jel állt rendelkezésre.",
                    "suggestion": "Vessük össze a kiadási előzményekkel.",
                    "evaluation_ids": [item["evaluation"]["id"] for item in data]}
        if role == "benchmark":
            assert "outcome" not in data and "evaluation" not in data
            return {"abstain": False, "probabilities": forecast_probabilities([0.2, 0.6, 0.8, 0.9])}
        raise AssertionError(role)


class PipelineTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.state = Ledger(self.root)
        self.settings = read_json(ROOT / "config" / "settings.json")
        self.feed_items = [("Preview planning update", "signals", "Mon, 31 Dec 2029 12:00:00 GMT")]
        self.model = FakeModel()
        self.decisions = []
        self.pipeline = Pipeline(self.state, self.settings, PROMPTS, self.model,
                                 self.decisions, self.feed)

    def feed(self, source):
        return rss(self.feed_items if source["id"] == "github" else [])

    def cycle(self, day):
        now = START + timedelta(days=day)
        self.pipeline.collect(now)
        self.pipeline.analyze(now)

    def test_full_cycle_keeps_proof_and_appends_audited_decision(self):
        self.cycle(0)
        forecast, = self.state.records("forecasts")
        forecast_id = forecast["id"]
        self.assertEqual(forecast["probabilities"], {"3": 0.2, "5": 0.4, "10": 0.6, "20": 0.8})
        self.assertEqual(forecast["baseline"]["3"], 0.5)
        self.assertEqual(forecast["issued_at"], timestamp(START))
        self.assertEqual(self.model.roles[:4], ["analyst", "forecaster", "critic", "self_check"])
        check = self.state.get("self-checks", "2030-01-01-model")
        self.assertEqual(check["analysis_results"][0]["forecast_status"], "accepted")
        self.assertEqual(check["analysis_results"][0]["evidence_count"], 1)
        self.assertEqual(check["due_outcomes"], {"yes": 0, "no": 0, "unknown": 0, "unchecked": 0})
        observation, = self.state.records("observations")
        self.assertNotIn("title", observation)
        self.assertNotIn("excerpt", observation)
        self.cycle(3)
        unknown = current_evaluations(self.state)[(forecast_id, 3)]
        self.assertEqual(unknown["outcome"], "unknown")
        self.assertIsNone(unknown["brier"])
        self.assertEqual(self.state.get("self-checks", "2030-01-04-model")["due_outcomes"]["unknown"], 1)
        self.decisions.append({
            "forecast_id": forecast_id, "horizon_days": 3, "outcome": "no",
            "evidence_urls": [f"{SITE}/archive"], "reason": "A teljes időszak archívumát átnéztük.",
            "coverage_from": timestamp(START), "coverage_through": timestamp(START + timedelta(days=3)),
        })
        self.feed_items = [("Project Horizon released", "release", "Sat, 05 Jan 2030 06:23:00 GMT")]
        self.cycle(4)
        self.assertEqual(len(self.state.records("matches")), 1)
        self.feed_items = []
        for day in (5, 10, 20, 20):
            self.cycle(day)
        outcomes = current_evaluations(self.state)
        self.assertEqual([outcomes[(forecast_id, day)]["outcome"] for day in (3, 5, 10, 20)],
                         ["no", "yes", "yes", "yes"])
        self.assertEqual(outcomes[(forecast_id, 3)]["supersedes"], unknown["id"])
        self.assertEqual(outcomes[(forecast_id, 5)]["brier"], 0.36)
        self.assertEqual(len(self.state.records("evaluations")), 5)
        self.assertEqual(len(self.state.records("self-checks")), 6)
        self.assertEqual(len(self.state.records("forecasts")), 1)
        self.assertEqual(scorecard(self.state)[("technology", 20)]["scored"], 1)
        output = report(self.state)
        latest = self.state.get("self-checks", "2030-01-21-model")
        for key, question in SELF_CHECK_QUESTIONS.items():
            self.assertIn(f"### {question}", output)
            self.assertIn(latest[key], output)

        evaluation_id = outcomes[(forecast_id, 20)]["id"]
        examples = [{"topic": "technology", "purpose": "holdout", "evaluation_id": evaluation_id,
                     "evidence_at_issue": "Egy korai fejlesztési frissítés közzététele."}]
        cases = verified_cases(self.state, examples)
        result = benchmark(cases, FakeModel(), FakeModel(), 30)
        group = next(row for row in result["groups"]
                     if row["horizon_days"] == 20 and row["topic"] == "technology")
        self.assertEqual(group["paired"], 1)
        self.assertFalse(result["candidate_passes"])
        with self.assertRaisesRegex(ValueError, "predate"):
            verified_cases(self.state, [*examples, {
                "topic": "technology", "purpose": "prompt",
                "evaluation_id": outcomes[(forecast_id, 3)]["id"], "lesson": "Későbbi visszajelzés.",
            }])

    def test_trigger_delay_and_self_check_recovery(self):
        self.assertEqual(daily_slot(START - timedelta(seconds=1)), "2029-12-31")
        self.model.broken = True
        self.cycle(0)
        fallback, = self.state.records("self-checks")
        self.assertEqual(fallback["mode"], "fallback")
        self.assertTrue(all(fallback[key] for key in SELF_CHECK_QUESTIONS))
        for question in SELF_CHECK_QUESTIONS.values():
            self.assertIn(f"### {question}", report(self.state))
        self.assertFalse(self.state.records("forecasts"))
        self.model.broken = False
        self.pipeline.analyze(START + timedelta(hours=1))
        self.assertEqual({item["mode"] for item in self.state.records("self-checks")}, {"fallback", "model"})
        self.assertEqual(len(self.state.records("forecasts")), 1)
        self.cycle(3)
        latest = self.state.get("self-checks", "2030-01-04-model")
        self.assertEqual(latest["missed_daily_slots"], 2)

    def test_original_self_check_record_remains_readable(self):
        self.state.put("self-checks", "2030-01-01-model", {
            "slot": "2030-01-01", "mode": "model", "answer": "Korábbi önellenőrzés.",
        })
        output = report(self.state)
        self.assertIn("### Ki vagyok én?", output)
        self.assertIn("Korábbi önellenőrzés.", output)
        self.assertNotIn("### Miért ezt az eredményt kaptam meg?", output)

    def test_rejects_future_or_unapproved_manual_resolution(self):
        self.cycle(0)
        forecast, = self.state.records("forecasts")
        self.decisions.append({
            "forecast_id": forecast["id"], "horizon_days": 5, "outcome": "yes",
            "evidence_urls": ["https://invalid.example/release"], "reason": "Ellenőrzés.",
            "event_at": timestamp(START + timedelta(days=2)),
        })
        with self.assertRaisesRegex(ValueError, "elapsed deadline"):
            self.cycle(3)
        with self.assertRaisesRegex(ValueError, "outside configured"):
            self.cycle(5)


class FeedTests(unittest.TestCase):
    def test_atom_preserves_published_time_and_deduplicates(self):
        source = read_json(ROOT / "config" / "settings.json")["sources"][3]
        item = (b'<entry><title>Program &amp; service</title><link href="/government/news/example"/>'
                b'<published>2029-12-29T11:00:00Z</published><updated>2030-01-01T05:00:00Z</updated>'
                b'<summary>&lt;b&gt;Brief&lt;/b&gt;</summary></entry>')
        data = b'<feed xmlns="http://www.w3.org/2005/Atom">' + item * 2 + b"</feed>"
        (record,) = parse_feed(data, source, START)
        self.assertEqual(record["excerpt"], "Brief")
        self.assertEqual(record["published_from"], "2029-12-29T11:00:00.000000+00:00")
        self.assertEqual(record["url"], "https://www.gov.uk/government/news/example")

    def test_rejects_external_links_and_xml_entities(self):
        source = read_json(ROOT / "config" / "settings.json")["sources"][0]
        for body in (
            b'<!DOCTYPE rss [<!ENTITY sample "example">]><rss><channel>&sample;</channel></rss>',
            b"<rss><channel><item><title>Title</title><link>https://invalid.example</link></item></channel></rss>",
        ):
            with self.subTest(body=body):
                entries, status = read_sources([source], START, lambda _, document=body: document)
                self.assertEqual(entries, {})
                self.assertEqual(status["github"]["state"], "error")

    def test_govuk_updated_is_not_a_publication_date(self):
        entry = {"title": "Programme launch", "url": "https://www.gov.uk/government/news/programme",
                 "updated_at": "2030-01-04T12:00:00Z"}
        publication = {"title": entry["title"], "base_path": "/government/news/programme",
                       "first_published_at": "2030-01-03T12:00:00Z",
                       "public_updated_at": "2030-01-04T12:00:00Z"}

        def content_api(url, hosts):
            self.assertEqual(url, "https://www.gov.uk/api/content/government/news/programme")
            self.assertEqual(hosts, ["www.gov.uk"])
            return json.dumps(publication).encode()

        first, last, _ = govuk_publication(entry, content_api)
        self.assertEqual(instant(first), instant(publication["first_published_at"]))
        self.assertEqual(instant(last), instant(entry["updated_at"]))
        publication["title"] = "An unrelated news release"
        self.assertIsNone(govuk_publication(entry, content_api))

    def test_refuses_nonmonotonic_or_nonfinite_probabilities(self):
        for values in ([.8, .1, .2, .4], [.2, .3, .4, float("nan")], [-.1, .3, .7, 1.1]):
            with self.subTest(values=values), self.assertRaises(ValueError):
                probabilities(forecast_probabilities(values))

    def test_openai_contract_rejects_schema_mismatch(self):
        settings = read_json(ROOT / "config" / "settings.json")
        class Response:
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                pass

            def read(self, size):
                return json.dumps({"status": "completed", "output": [
                    {"type": "message", "content": [{"type": "output_text", "text": '{"answer":"Hiányos válasz."}'}]}
                ]}).encode()

        with patch("adam.model.build_opener") as opener:
            opener.return_value.open.return_value = Response()
            with self.assertRaisesRegex(ModelError, "invalid_or_unavailable"):
                ModelClient(settings, PROMPTS, api_key="test", runtime=False).call("self_check", {})
            request = opener.return_value.open.call_args.args[0]
            self.assertEqual(json.loads(request.data)["text"]["format"]["name"], "self_check")
            self.assertEqual(json.loads(request.data)["text"]["format"]["schema"]["required"],
                             list(SELF_CHECK_QUESTIONS))


class GitPublicationTests(unittest.TestCase):
    def test_publish_retries_same_delta_without_duplicate_commits(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            upstream = root / "upstream"
            work = root / "work"
            git("init", "--bare", str(upstream))
            git("init", str(work))
            git("remote", "add", "origin", str(upstream), cwd=work)
            delta = root / "delta"
            Ledger(delta).put("collections", "2030-01-01", {
                "source_status": {}, "observation_ids": [], "collected_at": timestamp(START),
            })
            previous = Path.cwd()
            try:
                os.chdir(work)
                publish(root / "first", delta, "collect")
                publish(root / "retry", delta, "collect")
                snapshot(root / "verified")
            finally:
                os.chdir(previous)
            self.assertEqual(git("rev-list", "--count", "ledger", cwd=upstream).stdout.strip(), "1")
            self.assertTrue((root / "verified" / "README.md").is_file())
            self.assertTrue((root / "verified" / "records" / "collections" / "2030-01-01.json").is_file())
            with self.assertRaisesRegex(ValueError, "Unexpected file"):
                apply_delta(Ledger(root / "verified"), delta, "analyze", START)


if __name__ == "__main__":
    unittest.main()
