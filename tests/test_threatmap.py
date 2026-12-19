import ast
import contextlib
import io
import tempfile
import unittest
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from unittest.mock import patch

from adam import model as model_module
from adam import threatmap as tm
from adam.core import ROOT, identifier

NOW = datetime(2026, 12, 13, 9, 17, tzinfo=UTC)   # 10:17 Budapest, Sunday -> target 2026-12-20
TARGET = date(2026, 12, 20)


def snap(attacked, counts):
    return {"attacked": list(attacked), "counts": dict(counts)}


# A day on which Japan, Canada and Israel are all in the top five and botnets and web attacks are large.
LEAD = snap(["US", "JP", "CA", "AU", "IL"], {"botnets": 40, "scanners": 10, "webAttackers": 25})
# A day on which the challengers drop out of the ranking and scanners dominate.
QUIET = snap(["US", "DE", "FR", "IN", "CA"], {"botnets": 5, "scanners": 60, "webAttackers": 9})


def answer(values, reasoning="A gyakoriságból indulok ki."):
    payload = {"reasoning": reasoning}
    payload.update({qid: values.get(qid, 0.5) for qid in tm.QUESTION_IDS})
    return payload


class FakeClient:
    provider, name, output_format = "openai", "test-model", "json_schema"
    settings = {"max_output_tokens": 2000}

    def __init__(self, answers=None, error=None, received=False):
        self.answers, self.error, self.received = list(answers or []), error, received
        self.calls, self.requests = 0, []
        self.response_received, self.last_usage, self.last_error_detail = False, None, None

    def call(self, role, data):
        self.calls += 1
        self.requests.append((role, data))
        self.response_received = self.received
        if self.error:
            raise self.error
        self.last_usage = {"total_tokens": 222}
        return self.answers.pop(0)


class ThreatCase(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.ledger = tm.ThreatLedger(Path(self.folder.name))
        self.prompts = {"threatmap": "Becsüld meg a valószínűségeket."}

    def store_obs(self, day, snapshot, seen=None):
        seen = seen or datetime.combine(date.fromisoformat(day), time(12, 0), tzinfo=UTC)
        resolved = tm.resolve_all(snapshot)
        key = f"tm-obs-{day}-{identifier([day, snapshot])[:12]}"
        self.ledger.put("tm-observations", key, {
            "date": day, "attacked": snapshot["attacked"], "counts": snapshot["counts"],
            "outcomes": resolved, "first_seen_at": tm.timestamp(seen), "supersedes": None,
            "parser_version": tm.PARSER_VERSION})
        return key

    def load_history(self, lead_days=14, quiet_days=6, start=date(2026, 11, 20)):
        for offset in range(lead_days + quiet_days):
            day = (start + timedelta(days=offset)).isoformat()
            self.store_obs(day, LEAD if offset < lead_days else QUIET)

    def issue(self, now=NOW, client=None, model=False, phase="all", run_id="run1", attempt="1"):
        factory = (lambda: client) if client else None
        return tm.issue(self.ledger, now, run_id, model, phase, factory,
                        self.prompts if client else None, attempt)

    def publish(self, when, commit="c" * 40):
        ids = [item["id"] for item in self.ledger.records("tm-forecasts")]
        return tm.record_publication(self.ledger, ids, commit, when, "run1")


class ResolveTests(ThreatCase):
    def test_top3_membership_is_read_from_the_first_three_ranked_countries(self):
        self.assertTrue(tm.resolve(tm.QUESTIONS[2], LEAD))      # CA is 3rd
        self.assertFalse(tm.resolve(tm.QUESTIONS[2], QUIET))    # CA is 5th
        self.assertTrue(tm.resolve(tm.QUESTIONS[0], LEAD))      # JP is 2nd, top 5
        self.assertTrue(tm.resolve(tm.QUESTIONS[1], LEAD))      # IL is 5th, still top 5
        self.assertFalse(tm.resolve(tm.QUESTIONS[1], QUIET))    # IL is absent

    def test_a_share_question_compares_one_category_with_its_threshold(self):
        self.assertTrue(tm.resolve(tm.QUESTIONS[3], LEAD))      # botnets 40 >= 22
        self.assertFalse(tm.resolve(tm.QUESTIONS[3], QUIET))    # botnets 5
        self.assertTrue(tm.resolve(tm.QUESTIONS[4], QUIET))     # scanners 60 >= 58
        self.assertFalse(tm.resolve(tm.QUESTIONS[4], LEAD))
        self.assertTrue(tm.resolve(tm.QUESTIONS[5], LEAD))      # web 25 >= 19

    def test_a_question_is_unresolvable_when_the_snapshot_lacks_the_data(self):
        self.assertIsNone(tm.resolve(tm.QUESTIONS[0], snap(["US", "IN"], {})))
        self.assertIsNone(tm.resolve(tm.QUESTIONS[4], snap(["US", "IN", "CA"], {"botnets": 3})))
        self.assertIsNone(tm.resolve(tm.QUESTIONS[2], snap(["US", "IN"], {})))

    def test_resolve_all_covers_every_question(self):
        self.assertEqual(set(tm.resolve_all(LEAD)), set(tm.QUESTION_IDS))


class ScoreTests(ThreatCase):
    def test_laplace_smooths_toward_one_half(self):
        self.assertEqual(tm.laplace(0, 0), 0.5)
        self.assertEqual(tm.laplace(3, 3), 0.8)
        self.assertAlmostEqual(tm.laplace(2, 6), 3 / 8)

    def test_valid_probabilities_rejects_each_defect(self):
        good = {qid: 0.5 for qid in tm.QUESTION_IDS}
        self.assertIsNone(tm.valid_probabilities(good))
        self.assertEqual(tm.valid_probabilities({"attacked_jp_top5": 0.5}), "keys")
        self.assertEqual(tm.valid_probabilities({**good, "attacked_jp_top5": 1.5}), "range")
        self.assertEqual(tm.valid_probabilities({**good, "attacked_jp_top5": True}), "type")
        self.assertEqual(tm.valid_probabilities([0.5]), "shape")

    def test_brier_is_per_question_and_skips_unresolved_outcomes(self):
        probabilities = {qid: 0.25 for qid in tm.QUESTION_IDS}
        outcomes = {qid: True for qid in tm.QUESTION_IDS}
        outcomes["scanners_ge_58"] = None
        result = tm.score(probabilities, outcomes)
        self.assertEqual(result["resolved"], len(tm.QUESTIONS) - 1)
        self.assertNotIn("scanners_ge_58", result["briers"])
        self.assertAlmostEqual(result["brier"], (0.25 - 1) ** 2)

    def test_score_of_an_empty_resolution_is_none(self):
        probabilities = {qid: 0.5 for qid in tm.QUESTION_IDS}
        self.assertIsNone(tm.score(probabilities, {qid: None for qid in tm.QUESTION_IDS})["brier"])


class ObservationTests(ThreatCase):
    def test_the_first_reading_of_a_day_wins_and_is_not_overwritten(self):
        self.store_obs("2026-12-10", LEAD)
        key, created = tm.observe(self.ledger, datetime(2026, 12, 10, 20, 0, tzinfo=UTC),
                                  snap(["ZZ"], {"botnets": 1, "scanners": 9}))
        self.assertFalse(created)
        self.assertEqual(self.ledger.get("tm-observations", key)["attacked"], LEAD["attacked"])

    def test_a_new_day_stores_a_fresh_observation(self):
        key, created = tm.observe(self.ledger, NOW, LEAD)
        self.assertTrue(created)
        self.assertEqual(self.ledger.get("tm-observations", key)["date"], "2026-12-13")

    def test_recent_history_uses_the_window_strictly_before_the_target(self):
        self.load_history()
        observations = tm.active_observations(self.ledger)
        days, history = tm.recent_history(observations, TARGET.isoformat())
        self.assertEqual(len(days), tm.WINDOW)
        self.assertNotIn(TARGET.isoformat(), days)
        self.assertEqual(len(history["attacked_jp_top5"]), tm.WINDOW)


class IssueTests(ThreatCase):
    def test_the_reference_forecast_is_the_recent_frequency(self):
        self.load_history()
        summary = self.issue()
        forecast = self.ledger.get("tm-forecasts", tm.forecast_key(TARGET, "reference"))
        self.assertEqual(forecast["variant"], "reference")
        # Over the 20-day window ending before the target, JP is in the top five on the 14 lead days.
        self.assertAlmostEqual(forecast["probabilities"]["attacked_jp_top5"], tm.laplace(14, 20))
        self.assertIn(tm.forecast_key(TARGET, "reference"), summary["created"])

    def test_the_model_variant_is_reserved_then_recorded_valid(self):
        self.load_history()
        client = FakeClient([answer({"attacked_jp_top5": 0.9})])
        self.issue(client=client, model=True)
        forecast = self.ledger.get("tm-forecasts", tm.forecast_key(TARGET, "model"))
        self.assertEqual((forecast["status"], forecast["variant"]), ("valid", "model"))
        self.assertEqual(forecast["probabilities"]["attacked_jp_top5"], 0.9)
        self.assertEqual(forecast["model"]["model"], "test-model")

    def test_an_out_of_range_answer_is_recorded_invalid(self):
        self.load_history()
        client = FakeClient([answer({"attacked_jp_top5": 4.0})], received=True)
        self.issue(client=client, model=True)
        forecast = self.ledger.get("tm-forecasts", tm.forecast_key(TARGET, "model"))
        self.assertEqual((forecast["status"], forecast["reason"]), ("invalid", "range"))
        self.assertIsNone(forecast["probabilities"])

    def test_a_transport_error_without_a_body_is_missing(self):
        self.load_history()
        client = FakeClient(error=RuntimeError("boom"), received=False)
        self.issue(client=client, model=True)
        forecast = self.ledger.get("tm-forecasts", tm.forecast_key(TARGET, "model"))
        self.assertEqual(forecast["status"], "missing")

    def test_a_request_from_another_run_is_not_called_but_closed(self):
        self.load_history()
        self.issue(client=FakeClient(), model=True, phase="reserve")
        client = FakeClient([answer({})])
        tm.call_models(self.ledger, NOW, lambda: client, "run2", "1")
        forecast = self.ledger.get("tm-forecasts", tm.forecast_key(TARGET, "model"))
        self.assertEqual((forecast["status"], client.calls), ("missing", 0))

    def test_an_already_observed_target_is_skipped(self):
        self.store_obs(TARGET.isoformat(), LEAD)
        summary = self.issue()
        self.assertEqual(summary["skipped"], "target_already_observed")
        self.assertIsNone(self.ledger.get("tm-forecasts", tm.forecast_key(TARGET, "reference")))


class EvaluateTests(ThreatCase):
    def test_a_forecast_is_scored_against_its_target_day_observation(self):
        self.load_history()
        self.issue(client=FakeClient([answer({"attacked_jp_top5": 0.9})]), model=True)
        self.publish(NOW)
        self.store_obs(TARGET.isoformat(), LEAD)
        self.assertEqual(tm.evaluate(self.ledger, datetime(2026, 12, 20, 13, 0, tzinfo=UTC)), 2)
        evaluations = {item["variant"]: item for item in self.ledger.records("tm-evaluations")}
        self.assertTrue(all(item["live"] for item in evaluations.values()))
        self.assertAlmostEqual(evaluations["model"]["briers"]["attacked_jp_top5"], (0.9 - 1) ** 2)

    def test_a_forecast_of_a_retired_question_set_is_not_scored(self):
        self.load_history()
        self.issue()
        self.publish(NOW)
        key = tm.forecast_key(TARGET, "reference")
        old = dict(self.ledger.get("tm-forecasts", key))
        old.update({"id": "tm-old", "questions_version": 1, "target_date": TARGET.isoformat()})
        self.ledger.put("tm-forecasts", "tm-old", old)
        self.store_obs(TARGET.isoformat(), LEAD)
        tm.evaluate(self.ledger, datetime(2026, 12, 20, 13, 0, tzinfo=UTC))
        scored = {item["forecast_id"] for item in self.ledger.records("tm-evaluations")}
        self.assertIn(self.ledger.get("tm-forecasts", key)["id"], scored)
        self.assertNotIn("tm-old", scored)

    def test_outcomes_are_recomputed_from_the_stored_reading(self):
        stale = {"date": "2026-12-01", "attacked": LEAD["attacked"], "counts": LEAD["counts"],
                 "outcomes": {"attacked_in": True}, "first_seen_at": tm.timestamp(NOW), "supersedes": None,
                 "parser_version": tm.PARSER_VERSION}
        self.ledger.put("tm-observations", "tm-obs-stale", stale)
        observation = tm.active_observations(self.ledger)["2026-12-01"]
        self.assertEqual(set(tm.resolve_all(observation)), set(tm.QUESTION_IDS))

    def test_a_forecast_published_after_the_deadline_is_not_live(self):
        self.load_history()
        self.issue()
        self.publish(datetime(2026, 12, 20, 1, 0, tzinfo=UTC))   # after the 2026-12-19 23:00 UTC deadline
        self.store_obs(TARGET.isoformat(), LEAD)
        tm.evaluate(self.ledger, datetime(2026, 12, 20, 13, 0, tzinfo=UTC))
        evaluation = self.ledger.records("tm-evaluations")[0]
        self.assertEqual((evaluation["live"], evaluation["live_reason"]), (False, "late"))

    def test_an_unpublished_forecast_is_unverified(self):
        self.load_history()
        self.issue()
        self.store_obs(TARGET.isoformat(), LEAD)
        tm.evaluate(self.ledger, datetime(2026, 12, 20, 13, 0, tzinfo=UTC))
        self.assertEqual(self.ledger.records("tm-evaluations")[0]["live_reason"], "unverified")


class ReportTests(ThreatCase):
    def test_the_report_lists_the_questions_and_the_live_results(self):
        self.load_history()
        self.issue(client=FakeClient([answer({"attacked_jp_top5": 0.9})]), model=True)
        self.publish(NOW)
        self.store_obs(TARGET.isoformat(), LEAD)
        tm.evaluate(self.ledger, datetime(2026, 12, 20, 13, 0, tzinfo=UTC))
        text = tm.report(self.ledger, datetime(2026, 12, 20, 13, 0, tzinfo=UTC))
        self.assertIn("scanners_ge_58", text)
        self.assertIn("reference", text)
        self.assertIn("Modell mínusz referencia", text)


class CommandLineTests(ThreatCase):
    def run_cli(self, *args):
        out = io.StringIO()
        with patch.object(tm.sys, "argv", ["threatmap", *args]), contextlib.redirect_stdout(out):
            code = tm.main()
        return code, out.getvalue()

    def test_run_observe_stores_a_snapshot_and_writes_the_readme(self):
        state = Path(self.folder.name)
        with patch.object(tm, "take_snapshot", return_value=LEAD):
            code, output = self.run_cli("run", "--state", str(state), "--mode", "observe",
                                        "--now", NOW.isoformat())
        self.assertEqual(code, 0)
        self.assertIn("observe:", output)
        self.assertTrue((state / "README.md").exists())
        self.assertEqual(len(tm.ThreatLedger(state).records("tm-observations")), 1)

    def test_a_source_failure_is_reported_without_crashing(self):
        state = Path(self.folder.name)
        with patch.object(tm, "take_snapshot", side_effect=tm.ThreatError("bad_json")):
            code, _ = self.run_cli("run", "--state", str(state), "--now", NOW.isoformat())
        self.assertEqual(code, 1)


class ProbeTests(ThreatCase):
    def test_a_valid_probe_reports_the_model_and_probabilities(self):
        with patch.object(tm, "take_snapshot", return_value=LEAD):
            result = tm.probe(lambda: FakeClient([answer({})]), NOW)
        self.assertTrue(result["valid"])
        self.assertEqual(result["model"], "test-model")

    def test_an_invalid_probe_answer_is_flagged(self):
        with patch.object(tm, "take_snapshot", return_value=LEAD):
            result = tm.probe(lambda: FakeClient([{"reasoning": "x"}]), NOW)
        self.assertFalse(result["valid"])


class ConfirmTests(ThreatCase):
    def test_confirm_records_a_publication_for_forecasts_in_the_commit(self):
        self.load_history()
        self.issue()
        key = tm.forecast_key(TARGET, "reference")
        publication = tm.confirm(self.ledger, Path(self.folder.name), "a" * 40, NOW,
                                 verify=lambda state, commit: True, listing=lambda state, commit: [key])
        self.assertIsNotNone(publication)
        self.assertIn(key, self.ledger.get("tm-publications", publication)["forecast_ids"])

    def test_a_commit_missing_from_the_remote_is_refused(self):
        with self.assertRaises(tm.ThreatError):
            tm.confirm(self.ledger, Path(self.folder.name), "b" * 40, NOW,
                       verify=lambda state, commit: False, listing=lambda state, commit: [])


class StructureTests(ThreatCase):
    def test_take_snapshot_builds_ranked_countries_and_counts(self):
        def fetch(path):
            if path.startswith("top/attacked"):
                return [{"name": "US", "value": 9}, {"name": "IN", "value": 5}, {"bad": 1}]
            return {"botnets": 20, "scanners": 40, "junk": "x"}
        snapshot = tm.take_snapshot(fetch)
        self.assertEqual(snapshot["attacked"], ["US", "IN"])
        self.assertEqual(snapshot["counts"], {"botnets": 20, "scanners": 40})

    def test_extra_lists_are_collected_but_a_failing_one_never_costs_the_observation(self):
        def fetch(path):
            if path == "top/attackers?interval=day":
                return [{"name": "US", "value": 53}, {"name": "GB", "value": 5}, {"name": "x", "value": "bad"}]
            if path == "top/attacked?interval=hour":
                raise tm.ThreatError("bad_json")
            if path.startswith("top/"):
                return [{"name": "US", "value": 9}]
            return {"botnets": 20}
        snapshot = tm.take_snapshot(fetch)
        self.assertEqual(snapshot["extra"]["attackers_day"], [{"name": "US", "value": 53}, {"name": "GB", "value": 5}])
        self.assertNotIn("attacked_hour", snapshot["extra"])
        self.assertIn("attackers_hour", snapshot["extra"])

    def test_the_extra_lists_are_stored_with_the_observation_and_change_no_outcome(self):
        snapshot = dict(LEAD, extra={"attackers_day": [{"name": "US", "value": 53}]})
        key, created = tm.observe(self.ledger, NOW, snapshot)
        self.assertTrue(created)
        record = self.ledger.get("tm-observations", key)
        self.assertEqual(record["extra"], snapshot["extra"])
        self.assertEqual(record["outcomes"], tm.resolve_all(LEAD))

    def test_an_unexpected_shape_is_refused(self):
        with self.assertRaises(tm.ThreatError):
            tm.take_snapshot(lambda path: "not-json")

    def test_a_redirect_is_followed_only_within_radware_over_https(self):
        handler = tm.OrgRedirects()
        allow = []
        with patch.object(tm.HTTPRedirectHandler, "redirect_request", lambda *a: allow.append(a[-1]) or "req"):
            self.assertEqual(handler.redirect_request(None, None, 301, "", {},
                             "https://ltm-prod-api.radware.com/top/attacked"), "req")
            self.assertIsNone(handler.redirect_request(None, None, 301, "", {},
                              "https://evil.example.com/top/attacked"))
            self.assertIsNone(handler.redirect_request(None, None, 301, "", {},
                              "http://ltm-prod-api.radware.com/top/attacked"))
        self.assertEqual(allow, ["https://ltm-prod-api.radware.com/top/attacked"])

    def test_the_model_schema_matches_the_question_set(self):
        schema = model_module.SCHEMAS["threatmap"]["properties"]
        self.assertEqual(set(schema), {"reasoning", *tm.QUESTION_IDS})

    def test_the_lab_is_isolated_from_the_pipeline_and_the_other_labs(self):
        source = (ROOT / "adam" / "threatmap.py").read_text(encoding="utf-8")
        local = {node.module for node in ast.walk(ast.parse(source))
                 if isinstance(node, ast.ImportFrom) and node.level}
        self.assertTrue(local <= {"core", "model"}, local)
        for path in (ROOT / "adam").glob("*.py"):
            if path.name == "threatmap.py":
                continue
            imports = {node.module or "" for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
                       if isinstance(node, ast.ImportFrom)}
            self.assertNotIn("threatmap", imports, path.name)


if __name__ == "__main__":
    unittest.main()
