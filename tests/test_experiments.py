import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

from adam.core import HORIZONS, ROOT, Ledger, instant, read_json, timestamp
from adam.experiments import run_experiment
from adam.gitops import apply_delta
from adam.memory import recall
from adam.model import LIGHTNING_MODEL
from adam.report import report

PROPOSAL = instant("2030-02-01T10:00:00Z")
ISSUE = PROPOSAL + timedelta(hours=1)
NOW = ISSUE + timedelta(days=21)


class RecordedModel:
    def __init__(self, provider, name, key, winners, call_log):
        self.provider = provider
        self.name = name
        self.output_format = "prompt"
        self.key_name = "NVIDIA_API_KEY" if provider == "nvidia-nim" else "GROQ_API_KEY"
        self.api_key = key
        self.winners = winners
        self.call_log = call_log
        self.calls = 0

    def call(self, role, context):
        self.calls += 1
        self.call_log.append((self.name, role, context))
        if role == "benchmark_judge":
            return {"winner": next(self.winners)}
        high = self.name == LIGHTNING_MODEL or role == "benchmark_alternative" or bool(context.get("ledger_memory"))
        return {"abstain": False, "probabilities": {f"day_{day}": 0.8 if high else 0.4 for day in HORIZONS},
                "rationale": "A közzétételi ütemterv ismert.", "counterargument": "A dátum változhat."}


class ExperimentTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.ledger = Ledger(self.root / "ledger", self.root / "delta")
        self.settings = {"minimum_examples": 30, "examples": []}
        self.prompts = read_json(ROOT / "config" / "prompts.json")
        self.calls = []
        self.forecast("target", ISSUE)
        self.settings["examples"] = [
            {"evaluation_id": f"target-{day}", "topic": "technology", "purpose": "holdout",
             "evidence_at_issue": "Az ütemterv a közzététel lehetőségét jelzi.", "challenging": True}
            for day in HORIZONS
        ]
        for day in HORIZONS:
            self.evaluation(f"target-{day}", "target", day, ISSUE + timedelta(days=day))

    def forecast(self, key, issued):
        self.ledger.put("forecasts", key, {
            "topic": "technology", "analysis_id": "analysis-" + key,
            "event": {"subject": "Project Horizon", "source_id": "github", "marker": "released"},
            "issued_at": timestamp(issued), "proposal_at": timestamp(issued - timedelta(hours=1)),
            "deadlines": {str(day): timestamp(issued + timedelta(days=day)) for day in HORIZONS},
            "probabilities": {str(day): 0.4 for day in HORIZONS}, "evidence_ids": ["input-cited"],
        })

    def evaluation(self, key, forecast_id, day, checked, *, outcome="yes", supersedes=None):
        self.ledger.put("evaluations", key, {
            "forecast_id": forecast_id, "horizon_days": day, "outcome": outcome,
            "checked_at": timestamp(checked), "supersedes": supersedes, "brier": 0.36 if outcome == "yes" else 0.16,
            "evidence": {"observation": "input-old", "urls": ["https://github.blog/project-horizon"]},
        })

    def observation(self, key, observed, published):
        self.ledger.put("observations", key, {
            "topic": "technology", "source_id": "github", "observed_at": timestamp(observed),
            "published_through": timestamp(published), "url": f"https://github.blog/project-horizon-{key}",
        })

    def experiment(self, name, *, winners=(), missing=False):
        winners = iter(winners)

        def factory(settings, prompts, provider="groq", model="incumbent-model", **kwargs):
            key = None if missing and provider == "nvidia-nim" else "fake"
            return RecordedModel(provider, model, key, winners, self.calls)

        return run_experiment(self.ledger, name, self.settings, self.prompts, NOW, model_factory=factory)

    def test_lightning_same_event_and_all_horizons(self):
        result = self.experiment("lightning")
        self.assertEqual(result["state"], "complete")
        self.assertEqual(result["api_calls"]["total"], 2)
        self.assertEqual(self.calls[0][2], self.calls[1][2])
        self.assertEqual(self.calls[1][0], LIGHTNING_MODEL)
        self.assertEqual(self.calls[0][2]["as_of"], timestamp(PROPOSAL))
        self.assertEqual(self.calls[0][2]["deadlines"]["3"], timestamp(ISSUE + timedelta(days=3)))
        self.assertNotIn("outcome", self.calls[0][2])
        scored = [group for group in result["groups"] if group["topic"] == "technology"]
        self.assertEqual([group["horizon_days"] for group in scored], list(HORIZONS))
        self.assertTrue(all(group["paired_brier"] == {"incumbent": 0.36, "candidate": 0.04} for group in scored))
        self.assertFalse(result["candidate_passes"])

    def test_memory_cutoff_and_correction_keep_public_provenance(self):
        now = PROPOSAL - timedelta(days=1)
        self.observation("input-old", now, now)
        self.observation("input-cited", now, now)
        self.observation("input-later", ISSUE, now)
        self.observation("input-uncertain-date", now, ISSUE)
        self.forecast("prior", PROPOSAL - timedelta(days=7))
        self.evaluation("prior-original", "prior", 3, now - timedelta(days=1))
        self.evaluation("prior-corrected", "prior", 3, now, outcome="no", supersedes="prior-original")
        self.evaluation("prior-future", "prior", 3, PROPOSAL, supersedes="prior-corrected")
        analysis = {"topic": "technology", "conclusion": "Az ütemterv nyilvános.",
                    "uncertainty": "A közzététel dátuma változhat.", "evidence_ids": ["input-old"]}
        self.ledger.put("analyses", "analysis-old", {**analysis, "analyzed_at": timestamp(now)})
        self.ledger.put("analyses", "analysis-target", {**analysis, "analyzed_at": timestamp(now)})
        self.ledger.put("analyses", "analysis-later", {**analysis, "analyzed_at": timestamp(ISSUE)})

        result = self.experiment("memory")
        original, candidate = (row[2] for row in self.calls)
        self.assertEqual([entry["id"] for entry in original["prior_analyses"]], ["analysis-old"])
        self.assertNotIn("prior_analyses", candidate)
        self.assertEqual(result["memory"], {"events_with_memory": 1, "observations": 1, "verified_outcomes": 1})
        outcome = next(entry for entry in candidate["ledger_memory"] if entry["kind"] == "verified_outcome")
        self.assertEqual(outcome["evaluation_id"], "prior-corrected")
        self.assertEqual(outcome["supersedes_evaluation_id"], "prior-original")
        self.assertEqual(outcome["official_evidence"]["observation"], "input-old")
        self.assertEqual(outcome["outcome"], "no")
        retrieved = recall(self.ledger, self.ledger.get("forecasts", "target"), ISSUE)
        self.assertIn("prior-future", {entry.get("evaluation_id") for entry in retrieved})

    def test_pair_verifies_both_orders_and_abstains_on_disagreement(self):
        result = self.experiment("pair", winners=("B", "A"))
        self.assertEqual(result["api_calls"], {"incumbent": 1, "candidate": 3, "total": 4})
        _, _, forward, reverse = self.calls
        self.assertEqual(forward[2]["B"], reverse[2]["A"])
        self.assertEqual(forward[2]["A"], reverse[2]["B"])
        self.assertNotIn("A", self.calls[1][2])
        self.assertEqual(result["groups"][0]["paired_brier"]["candidate"], 0.04)
        result = self.experiment("pair", winners=("B", "B"))
        self.assertEqual(result["groups"][0]["coverage_counts"], {"incumbent": 1, "candidate": 0})

    def test_tfidf_forecast_replay_compares_two_memory_rankers(self):
        known = PROPOSAL - timedelta(days=1)
        self.observation("input-old", known, known)
        result = self.experiment("memory-tfidf")
        self.assertEqual(result["api_calls"]["total"], 2)
        self.assertEqual(result["state"], "complete")
        for _, role, context in self.calls:
            self.assertEqual(role, "benchmark")
            self.assertEqual(context["ledger_memory"][0]["observation_id"], "input-old")
            self.assertNotIn("prior_analyses", context)

    def test_no_holdout_and_missing_key_are_logged_without_calls(self):
        result = self.experiment("lightning", missing=True)
        self.assertEqual(result["missing_keys"], ["NVIDIA_API_KEY"])
        self.assertEqual(result["state"], "missing_api_key")
        for entry in self.settings["examples"]:
            entry["challenging"] = False
        result = self.experiment("pair")
        self.assertEqual(result["state"], "no_holdout")
        self.assertEqual(result["api_calls"]["total"], 0)
        self.assertFalse(self.calls)

    def test_only_experiment_record_can_be_published_from_delta(self):
        patch = Ledger(self.ledger.output, self.root / "experiment-delta")
        result = run_experiment(patch, "memory", {**self.settings, "examples": []}, self.prompts, NOW)
        published = Ledger(self.root / "published")
        apply_delta(published, patch.output, "forecast-experiment", NOW)
        self.assertEqual(published.records("forecast-experiments"), [result])
        self.assertIn("minta hiányzik", report(published))
        with self.assertRaises(ValueError):
            apply_delta(published, patch.output, "analyze", NOW)
