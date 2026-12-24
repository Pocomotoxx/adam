import json
import math
import os
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch
from xml.sax.saxutils import escape

from adam import observer
from adam.core import ROOT, TOPICS, Ledger, daily_slot, instant, read_json, timestamp
from adam.evaluation import baselines, current_evaluations, evaluate, scorecard, window_covered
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
    provider = "custom"
    output_format = "json_schema"

    def __init__(self, broken=False):
        self.broken = broken
        self.roles = []

    def call(self, role, data):
        self.roles.append(role)
        if self.broken:
            raise ModelError("simulated_outage")
        if role == "self_check":
            assert data["question"] == "Ki vagyok én?"
            return {"answer": "Az ADAM vagyok. Evaneszcens próbajelentést adok."}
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


class CapturingModel(FakeModel):
    """Remembers the context handed to the analyst, so a test can see what the model was shown."""

    def __init__(self):
        super().__init__()
        self.analyst_contexts = []

    def call(self, role, data):
        if role == "analyst":
            self.analyst_contexts.append(data)
        return super().call(role, data)


class PipelineTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.state = Ledger(self.root)
        self.settings = read_json(ROOT / "config" / "settings.json")
        self.feed_items = [("Project Horizon planning update", "signals", "Mon, 31 Dec 2029 12:00:00 GMT")]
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
        for kind in ("forecasts", "analyses", "self-checks"):
            self.assertEqual({item["rules_version"] for item in self.state.records(kind)}, {"4"}, kind)
        self.assertEqual(forecast["issued_at"], timestamp(START))
        self.assertEqual(self.model.roles[:4], ["self_check", "analyst", "forecaster", "critic"])
        observation, = self.state.records("observations")
        self.assertNotIn("title", observation)
        self.assertNotIn("excerpt", observation)
        self.cycle(3)
        unknown = current_evaluations(self.state)[(forecast_id, 3)]
        self.assertEqual(unknown["outcome"], "unknown")
        self.assertIsNone(unknown["brier"])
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
        self.assertIn("Ki vagyok én?", report(self.state))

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
        self.assertEqual(self.state.records("self-checks")[0]["mode"], "fallback")
        self.assertFalse(self.state.records("forecasts"))
        self.model.broken = False
        self.pipeline.analyze(START + timedelta(hours=1))
        self.assertEqual({item["mode"] for item in self.state.records("self-checks")}, {"fallback", "model"})
        self.assertEqual(len(self.state.records("forecasts")), 1)
        self.cycle(3)
        latest = self.state.get("self-checks", "2030-01-04-model")
        self.assertEqual(latest["missed_daily_slots"], 2)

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

    def test_new_observations_record_the_markers_field(self):
        self.cycle(0)
        observation, = self.state.records("observations")
        self.assertIn("markers", observation)  # M9: captured for the source+marker baseline
        self.assertIsInstance(observation["markers"], list)
        self.assertNotIn("title", observation)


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

    def test_chat_contract_rejects_schema_mismatch(self):
        settings = read_json(ROOT / "config" / "settings.json")
        class Response:
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                pass

            def read(self, size):
                return json.dumps({"choices": [
                    {"finish_reason": "stop", "message": {"content": '{"answer":42}'}}
                ]}).encode()

        with patch("adam.model.build_opener") as opener:
            opener.return_value.open.return_value = Response()
            with self.assertRaisesRegex(ModelError, "schema_mismatch"):
                ModelClient(settings, PROMPTS, api_key="test", runtime=False).call("self_check", {})
            request = opener.return_value.open.call_args.args[0]
            self.assertEqual(json.loads(request.data)["response_format"]["json_schema"]["name"], "self_check")


class AbstainReasonTests(unittest.TestCase):
    def test_the_reason_for_abstaining_is_kept_and_shown_but_never_blocks_the_analysis(self):
        class Abstaining(FakeModel):
            reason = "Nincs közelgő, címben ellenőrizhető esemény."

            def call(self, role, data):
                answer = super().call(role, data)
                if role == "forecaster":
                    answer = {**answer, "abstain": True, "rationale": self.reason}
                return answer

        for reason, kept in ((Abstaining.reason, True), ("lásd https://x.example", False)):
            with self.subTest(kept=kept), tempfile.TemporaryDirectory() as folder:
                ledger = Ledger(Path(folder))
                model = Abstaining()
                model.reason = reason
                pipeline = Pipeline(ledger, read_json(ROOT / "config" / "settings.json"), PROMPTS, model, [],
                                    lambda source: rss([("Preview planning update", "signals",
                                                         "Mon, 31 Dec 2029 12:00:00 GMT")]
                                                       if source["id"] == "github" else []))
                pipeline.collect(START)
                pipeline.analyze(START)
                record, = [item for item in ledger.records("analyses") if item["topic"] == "technology"]
                self.assertEqual(record["forecast_status"], "abstained")
                self.assertEqual(record.get("abstain_reason"), reason if kept else None)
                content = observer.readable([record], [], [], START, START - timedelta(days=7))
                text = "\n".join(observer.render_content(content))
                self.assertEqual("*Miért tartózkodott:* Nincs közelgő" in text, kept)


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


class CoverageClosureTests(unittest.TestCase):
    """M1+M2: a never-matched forecast closes as "no" only once the feed was observed without a gap."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.ledger = Ledger(Path(self.temp.name))
        self.settings = read_json(ROOT / "config" / "settings.json")
        issued = instant("2030-02-01T00:00:00Z")
        self.now = issued + timedelta(days=6)  # past the 3 and 5 day deadlines, before 10 and 20
        self.ledger.put("forecasts", "f1", {
            "topic": "economy", "event": {"source_id": "fed", "subject": "Federal Reserve",
                                          "marker": "fomc statement"},
            "resolution_hosts": ["www.federalreserve.gov"], "issued_at": timestamp(issued),
            "deadlines": {str(day): timestamp(issued + timedelta(days=day)) for day in (3, 5, 10, 20)},
            "probabilities": {"3": 0.2, "5": 0.3, "10": 0.4, "20": 0.6},
            "baseline": {"3": 0.5, "5": 0.5, "10": 0.5, "20": 0.5}})

    def span(self, day_from, day_through, ok=True):
        base = instant("2030-02-01T00:00:00Z")
        return {"fed": {"ok": ok, "items": 5,
                        "from": timestamp(base + timedelta(days=day_from)),
                        "through": timestamp(base + timedelta(days=day_through))}}

    def evaluate_now(self):
        evaluate(self.ledger, {}, {"fed": {"state": "ok"}}, self.settings, [], self.now)
        return {day: item["outcome"] for (key, day), item in current_evaluations(self.ledger).items()}

    def test_elapsed_horizons_close_as_no_when_the_window_was_covered_without_a_gap(self):
        # Two overlapping snapshots together span from before issuance to after the 5 day deadline.
        self.ledger.put("collections", "2030-02-01", {"coverage": self.span(-2, 4)})
        self.ledger.put("collections", "2030-02-05", {"coverage": self.span(3, 9)})
        outcomes = self.evaluate_now()
        self.assertEqual(outcomes[3], "no")
        self.assertEqual(outcomes[5], "no")
        self.assertNotIn(10, outcomes)  # deadline not yet elapsed
        closed = [item for (key, day), item in current_evaluations(self.ledger).items() if day == 3][0]
        self.assertEqual(closed["brier"], __import__('adam.evaluation', fromlist=['brier']).brier(0.2, 'no'))
        self.assertEqual(closed["evidence"], {"reason": "covered_no_match", "urls": []})

    def test_a_gap_between_snapshots_leaves_the_outcome_unknown(self):
        self.ledger.put("collections", "2030-02-01", {"coverage": self.span(-2, 1)})
        self.ledger.put("collections", "2030-02-05", {"coverage": self.span(4, 9)})  # gap over days 1..4
        self.assertEqual(self.evaluate_now()[3], "unknown")

    def test_an_unsuccessful_fetch_does_not_count_as_coverage(self):
        self.ledger.put("collections", "2030-02-01", {"coverage": self.span(-2, 9, ok=False)})
        self.assertEqual(self.evaluate_now()[3], "unknown")

    def test_window_covered_needs_both_ends_of_the_window(self):
        self.ledger.put("collections", "2030-02-01", {"coverage": self.span(0, 9)})  # starts after issuance
        issued = instant("2030-02-01T00:00:00Z")
        self.assertFalse(window_covered(self.ledger, "fed", issued - timedelta(days=1),
                                        issued + timedelta(days=3)))
        self.assertTrue(window_covered(self.ledger, "fed", issued + timedelta(days=1),
                                       issued + timedelta(days=3)))


class RecurringForecastTests(unittest.TestCase):
    """M3: a regular publication can be forecast again once the previous forecast has closed, and a
    match already in the feed does not block issuance."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.ledger = Ledger(Path(self.temp.name))
        self.settings = read_json(ROOT / "config" / "settings.json")
        self.now = instant("2030-03-01T00:00:00Z")

        class AcceptingCritic(FakeModel):
            def call(self, role, data):
                assert role == "critic"
                return {"accept": True, "reason": "Cím alapján ellenőrizhető."}

        self.pipeline = Pipeline(self.ledger, self.settings, {"version": "t"}, AcceptingCritic(), [])
        self.entry = {"id": "obs1", "source_id": "fed", "topic": "economy",
                      "url": "https://www.federalreserve.gov/a",
                      "title": "Federal Reserve issues FOMC statement",
                      "published_from": timestamp(self.now - timedelta(days=1))}

    def issue(self, analysis_id, now=None):
        result = {"abstain": False, "source_id": "fed", "subject": "Federal Reserve",
                  "marker": "fomc statement", "evidence_ids": ["obs1"],
                  "probabilities": forecast_probabilities([0.2, 0.3, 0.4, 0.6]),
                  "rationale": "Rendszeres közlés.", "counterargument": "Elhalasztható."}
        return self.pipeline.issue_forecast(result, "economy", now or self.now,
                                            {"obs1": self.entry}, {"obs1"}, {}, analysis_id)

    def resolve(self, forecast_id):
        for index, day in enumerate((3, 5, 10, 20)):
            self.ledger.put("evaluations", f"ev{index}", {
                "forecast_id": forecast_id, "horizon_days": day, "outcome": "no",
                "supersedes": None, "checked_at": timestamp(self.now), "brier": 0.09})

    def test_a_matching_title_in_the_feed_does_not_block_a_new_forecast(self):
        key = self.issue("2030-03-01-economy")
        self.assertRegex(key, r"^[0-9a-f]{32}$")
        self.assertEqual(self.ledger.get("forecasts", key)["event"]["marker"], "fomc statement")

    def test_the_same_event_cannot_be_forecast_twice_while_one_is_open(self):
        self.issue("2030-03-01-economy")
        self.assertEqual(self.issue("2030-03-01-economy"), "duplicate")      # same analysis, idempotent
        self.assertEqual(self.issue("2030-03-08-economy"), "duplicate_open")  # another day, still open

    def test_a_closed_event_can_be_forecast_again(self):
        first = self.issue("2030-03-01-economy")
        self.resolve(first)
        second = self.issue("2030-03-08-economy", now=self.now + timedelta(days=7))
        self.assertRegex(second, r"^[0-9a-f]{32}$")
        self.assertNotEqual(first, second)
        self.assertEqual(len(self.ledger.records("forecasts")), 2)


class VoidForecastTests(unittest.TestCase):
    """M8: a malformed forecast is retired from scoring by a reviewed "void" decision, without
    evidence or an elapsed deadline, and it stops counting as unknown or open."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.ledger = Ledger(Path(self.temp.name))
        self.settings = read_json(ROOT / "config" / "settings.json")
        issued = instant("2030-04-01T00:00:00Z")
        self.now = issued + timedelta(days=6)  # the 3 and 5 day deadlines have elapsed, 10 and 20 not
        self.ledger.put("forecasts", "f1", {
            "topic": "society", "event": {"source_id": "dfe", "subject": "nemzeti tanterv",
                                          "marker": "reform"},
            "resolution_hosts": ["www.gov.uk"], "issued_at": timestamp(issued),
            "deadlines": {str(day): timestamp(issued + timedelta(days=day)) for day in (3, 5, 10, 20)},
            "probabilities": {"3": 0.2, "5": 0.3, "10": 0.4, "20": 0.6},
            "baseline": {"3": 0.5, "5": 0.5, "10": 0.5, "20": 0.5}})
        self.void = [{"forecast_id": "f1", "horizon_days": day, "outcome": "void",
                      "reason": "A tárgy magyar nyelvű, az angol címben nem jelenhet meg."}
                     for day in (3, 5, 10, 20)]

    def test_a_void_decision_retires_the_forecast_without_a_brier_and_supersedes_unknown(self):
        from adam.evaluation import evaluate
        evaluate(self.ledger, {}, {"dfe": {"state": "ok"}}, self.settings, [], self.now)  # first: unknown
        unknown = [item for (key, day), item in current_evaluations(self.ledger).items() if day == 3][0]
        self.assertEqual(unknown["outcome"], "unknown")
        self.ledger2 = evaluate  # keep name tidy
        evaluate(self.ledger, {}, {"dfe": {"state": "ok"}}, self.settings, self.void, self.now)
        current = current_evaluations(self.ledger)
        voided = current[("f1", 3)]
        self.assertEqual(voided["outcome"], "void")
        self.assertIsNone(voided["brier"])
        self.assertEqual(voided["supersedes"], unknown["id"])
        # The 10 and 20 day horizons are not yet due, so no evaluation exists for them.
        self.assertNotIn(("f1", 10), current)

    def test_void_is_excluded_from_the_scorecard_and_leaves_no_open_forecast(self):
        from adam.evaluation import evaluate, scorecard
        from adam.pipeline import active_forecasts
        after = instant("2030-04-01T00:00:00Z") + timedelta(days=30)  # all deadlines elapsed
        evaluate(self.ledger, {}, {"dfe": {"state": "ok"}}, self.settings, self.void, after)
        self.assertEqual({item["outcome"] for item in self.ledger.records("evaluations")}, {"void"})
        self.assertEqual(scorecard(self.ledger), {})  # no scored group remains
        self.assertEqual(active_forecasts(self.ledger, after), [])

    def test_a_void_decision_needs_a_reason(self):
        from adam.evaluation import resolution_decisions
        bad = [{"forecast_id": "f1", "horizon_days": 3, "outcome": "void", "reason": "   "}]
        forecasts = {item["id"]: item for item in self.ledger.records("forecasts")}
        with self.assertRaisesRegex(ValueError, "reason"):
            resolution_decisions(bad, forecasts, self.settings, self.now)


class LearningGateTests(unittest.TestCase):
    """M4: the gate is one combined decision with a forecast-clustered bootstrap interval on the
    candidate-minus-incumbent paired Brier, not a per-group gate needing 30 cases in each group."""

    def gate(self, forecasts, minimum):
        from adam.learning import score_benchmark

        def predict(forecast, context):
            return {"incumbent": {"3": 0.5}, "candidate": {"3": 0.9}}  # candidate clearly better

        holdout = []
        for index in range(forecasts):
            forecast = {"id": f"f{index}", "topic": "technology",
                        "event": {"source_id": "github", "subject": "x", "marker": "released"},
                        "issued_at": timestamp(START)}
            evaluation = {"forecast_id": f"f{index}", "horizon_days": 3, "outcome": "yes"}
            holdout.append((forecast, evaluation, {"purpose": "holdout", "evidence_at_issue": "snap"}))
        return score_benchmark([], predict, minimum, holdout=holdout)

    def test_enough_forecasts_with_a_clearly_better_candidate_pass(self):
        result = self.gate(10, 5)
        self.assertTrue(result["candidate_passes"])
        self.assertEqual((result["paired_cases"], result["forecasts"]), (10, 10))
        self.assertLess(result["difference_ci"][1], 0)  # the whole interval favours the candidate

    def test_too_few_paired_cases_cannot_pass_however_good(self):
        self.assertFalse(self.gate(3, 20)["candidate_passes"])


class VersionScorecardTests(unittest.TestCase):
    """M7: scored cases are broken down by model, prompt version and rules version, so a change in
    any of them does not vanish into one mixed average."""

    def test_scored_cases_split_by_model_prompt_and_rules(self):
        from adam.evaluation import version_scorecard
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        ledger = Ledger(Path(temp.name))
        for fid, model, prompt, outcome, score in (("f1", "m-a", "1.5", "yes", 0.04),
                                                    ("f2", "m-b", "1.6", "no", 0.49)):
            ledger.put("forecasts", fid, {"topic": "technology", "model": model, "model_provider": "p",
                                          "prompt_version": prompt, "rules_version": "3"})
            ledger.put("evaluations", f"e-{fid}", {
                "forecast_id": fid, "horizon_days": 3, "outcome": outcome, "brier": score,
                "baseline_brier": 0.25, "supersedes": None, "checked_at": timestamp(START), "evidence": {}})
        card = version_scorecard(ledger)
        self.assertEqual(card[("m-a", "1.5", "3")], {"scored": 1, "brier": 0.04, "baseline": 0.25})
        self.assertEqual(card[("m-b", "1.6", "3")]["scored"], 1)
        self.assertEqual(set(card), {("m-a", "1.5", "3"), ("m-b", "1.6", "3")})


class MarkerBaselineTests(unittest.TestCase):
    """M9: observations keep the markers matched in the title (not the title), and the baseline is the
    chance that a title with both the subject and the marker appears within the horizon."""

    EVENT = {"source_id": "github", "subject": "GitHub CLI", "marker": "released"}

    def test_public_observation_keeps_matched_markers_without_the_title(self):
        from adam.feeds import public_observation
        observation = public_observation(
            {"id": "x", "title": "titok", "excerpt": "e", "source_id": "s", "observed_at": "t"}, ["released"])
        self.assertEqual(observation["markers"], ["released"])
        self.assertNotIn("title", observation)
        self.assertNotIn("id", observation)
        self.assertEqual(public_observation({"title": "t"}, [])["markers"], [])  # recorded, none matched
        self.assertNotIn("markers", public_observation({"title": "t"}))  # pre-capture record

    def build(self, titles, subject=0, marker=0):
        """One title a day; the first `subject` of them name GitHub CLI, the first `marker` carry the marker."""
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        ledger = Ledger(Path(temp.name))
        for index in range(titles):
            self.observe(ledger, index, "github-cli-news" if index < subject else "other-news",
                         ["released"] if index < marker else [])
        return ledger

    def observe(self, ledger, index, slug, markers, **extra):
        when = timestamp(START + timedelta(days=index))
        ledger.put("observations", f"o{index}", {
            "source_id": "github", "topic": "technology", "published_from": when, "observed_at": when,
            "url": f"https://github.blog/changelog/{index}-{slug}/", "markers": markers, **extra})

    def expected(self, rate):
        return {str(day): round(1 - math.exp(-rate * day), 8) for day in (3, 5, 10, 20)}

    def test_the_baseline_needs_the_subject_and_the_marker_together(self):
        ledger, now = self.build(40, subject=4, marker=10), START + timedelta(days=40)
        self.assertEqual(baselines(ledger, "technology", self.EVENT, now), self.expected(4 / 40 * 11 / 42))
        rare = baselines(ledger, "technology", {**self.EVENT, "subject": "Package firewall"}, now)
        self.assertEqual(rare, self.expected(1 / 40 * 11 / 42))  # copied from a title, so seen at least once

    def test_an_updated_page_counts_once_and_later_titles_do_not_count(self):
        ledger, now = self.build(40, subject=4, marker=10), START + timedelta(days=40)
        before = baselines(ledger, "technology", self.EVENT, now)
        first = ledger.get("observations", "o0")
        ledger.put("observations", "o0-updated", {key: value for key, value in first.items()
                                                  if key not in {"id", "schema_version"}})
        self.observe(ledger, 41, "github-cli-news", ["released"])
        self.assertEqual(baselines(ledger, "technology", self.EVENT, now), before)

    def test_too_few_titles_fall_back_to_the_topic_rate(self):
        ledger = self.build(19, subject=5, marker=5)
        self.assertEqual(set(baselines(ledger, "technology", self.EVENT, START + timedelta(days=20)).values()), {0.5})

    def test_titles_from_before_marker_capture_do_not_count_for_the_marker(self):
        ledger, now = self.build(40, subject=4, marker=10), START + timedelta(days=40)
        for index in range(40):
            record = {key: value for key, value in ledger.get("observations", f"o{index}").items()
                      if key not in {"id", "schema_version", "markers"}}
            ledger.put("observations", f"old{index}", {**record, "url": f"https://github.blog/changelog/old-{index}/"})
        self.assertEqual(baselines(ledger, "technology", self.EVENT, now), self.expected(4 / 40 * 11 / 42))

    def published(self, ledger, now):
        """Publish the same proposed forecast the way the publish job does, and read it back."""
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        delta = Ledger(Path(temp.name))
        delta.put("forecasts", "f1", {
            "topic": "technology", "event": self.EVENT, "issued_at": timestamp(START + timedelta(days=39)),
            "deadlines": {}, "baseline": {}})
        apply_delta(ledger, delta.output, "analyze", now)
        return ledger.get("forecasts", "f1")

    def test_publication_keeps_the_event_baseline(self):
        ledger, issued = self.build(40, subject=4, marker=10), START + timedelta(days=40)
        self.assertEqual(self.published(ledger, issued)["baseline"], self.expected(4 / 40 * 11 / 42))

    def test_republication_does_not_change_the_baseline(self):
        ledger, issued = self.build(40, subject=4, marker=10), START + timedelta(days=40)
        first = self.published(ledger, issued)
        self.observe(ledger, 41, "github-cli-news", ["released"])
        self.assertEqual(self.published(ledger, issued + timedelta(days=2)), first)


class FeedOrderingTests(unittest.TestCase):
    """K1: several gov.uk feeds carry no publish date, so recency must fall back to the update
    time (and then to when we first saw the item), never to the identifier."""

    def test_undated_entries_order_by_update_time_then_observation(self):
        from adam.pipeline import newest_first
        older = {"id": "zzz", "published_from": None, "updated_at": "2026-01-01T00:00:00+00:00",
                 "observed_at": "2026-06-01T00:00:00+00:00"}
        newer = {"id": "aaa", "published_from": None, "updated_at": "2026-05-01T00:00:00+00:00",
                 "observed_at": "2026-06-01T00:00:00+00:00"}
        self.assertGreater(newest_first(newer), newest_first(older))  # reverse-sorted, so newer leads
        first = {"id": "zzz", "published_from": None, "updated_at": None, "observed_at": "2026-03-01T00:00:00+00:00"}
        second = {"id": "aaa", "published_from": None, "updated_at": None, "observed_at": "2026-04-01T00:00:00+00:00"}
        self.assertGreater(newest_first(second), newest_first(first))


class KaggleCadenceTests(unittest.TestCase):
    """M11: the static Kaggle series should enter the analyst prompt when new, then at most once
    a week, instead of being restated in every day's analysis."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.state = Ledger(Path(self.temp.name))
        self.settings = read_json(ROOT / "config" / "settings.json")
        self.feed_items = [("Project Horizon planning update", "signals", "Mon, 31 Dec 2029 12:00:00 GMT")]
        self.model = CapturingModel()
        self.pipeline = Pipeline(self.state, self.settings, PROMPTS, self.model, [], self.feed)

    def feed(self, source):
        return rss(self.feed_items if source["id"] == "github" else [])

    def cycle(self, day):
        now = START + timedelta(days=day)
        self.pipeline.collect(now)
        self.pipeline.analyze(now)

    def test_static_series_enter_the_prompt_when_new_then_at_most_weekly(self):
        kaggle = [{"id": "kaggle-tech", "kind": "dataset", "topic": "technology",
                   "summary": "Történeti idősor.", "statistics": [], "observed_at": timestamp(START)}]
        with patch("adam.pipeline.context_for_topic",
                   side_effect=lambda ledger, datasets, topic, now: list(kaggle) if topic == "technology" else []):
            self.cycle(0)
            self.feed_items = [("Project Horizon planning revised", "signals", "Tue, 01 Jan 2030 12:00:00 GMT")]
            self.cycle(1)
        technology = sorted((item for item in self.state.records("analyses") if item["topic"] == "technology"),
                            key=lambda item: item["slot"])
        self.assertTrue(technology[0].get("kaggle_shown"))       # first analysis cites the series
        self.assertNotIn("kaggle_shown", technology[1])          # the next day does not repeat them
        shown = [context["historical_kaggle_statistics"] for context in self.model.analyst_contexts
                 if context["topic"] == TOPICS["technology"]]
        self.assertTrue(shown[0])
        self.assertFalse(shown[1])


if __name__ == "__main__":
    unittest.main()
