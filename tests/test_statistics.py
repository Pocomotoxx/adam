import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

from adam.core import HORIZONS, Ledger, instant, timestamp
from adam.gitops import apply_delta
from adam.report import report
from adam.statistics import (
    forecast_diagnostics,
    load_memory_cases,
    run_memory_evaluation,
)

NOW = instant("2026-12-20T12:00:00Z")


class StatisticsTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.ledger = Ledger(self.root / "input", self.root / "delta")

    def observation(self, key, path, source, known):
        self.ledger.put("observations", key, {
            "topic": "technology", "source_id": source, "url": f"https://example.com/{path}",
            "published_through": timestamp(known), "observed_at": timestamp(known),
        })

    def test_rankers_share_cutoff_and_score_on_the_same_labels(self):
        self.assertEqual(len(load_memory_cases()), 9)
        cutoff = NOW - timedelta(days=1)
        self.observation("relevant", "orchard", "alternate", cutoff - timedelta(seconds=1))
        self.observation("unrelated", "lecture", "source", cutoff - timedelta(seconds=1))
        self.observation("future-article", "orchards", "source", cutoff)
        query = {"id": "orchard", "query": "orchards", "topic": "technology", "source_id": "source",
                 "as_of": timestamp(cutoff), "relevant_ids": ["relevant"]}
        result = run_memory_evaluation(self.ledger, NOW, [
            query, {**query, "id": "missing", "relevant_ids": ["future-article"]},
        ])
        self.assertEqual(result["evaluated_queries"], 1)
        self.assertEqual(result["queries"][0]["available_records"], 2)
        self.assertEqual(result["metrics"]["word_overlap"]["recall_at_k"], 0)
        self.assertEqual(result["metrics"]["tfidf"]["mrr_at_k"], 1)
        self.assertEqual(result["queries"][0]["methods"]["tfidf"]["returned_ids"][0], "relevant")
        self.assertEqual(result["skipped"][0]["missing_ids"], ["future-article"])

    def forecast(self, key, probabilities, issued):
        self.ledger.put("forecasts", key, {
            "topic": "technology", "event": {"subject": key, "marker": "released", "source_id": "github"},
            "issued_at": timestamp(issued), "deadlines": {
                str(day): timestamp(issued + timedelta(days=day)) for day in HORIZONS},
            "probabilities": dict(zip((str(day) for day in HORIZONS), probabilities, strict=True)),
            "baseline": {str(day): 0.5 for day in HORIZONS},
        })

    def evaluation(self, key, forecast_id, outcome, checked, *, supersedes=None):
        self.ledger.put("evaluations", key, {
            "forecast_id": forecast_id, "horizon_days": 3, "outcome": outcome,
            "checked_at": timestamp(checked), "supersedes": supersedes,
        })

    def test_forecast_diagnostics_honors_due_dates_and_as_of_corrections(self):
        issued = NOW - timedelta(days=5)
        self.forecast("positive", [0.2, 0.8, 0.9, 1.0], issued)
        self.forecast("negative", [0.8, 0.8, 0.9, 1.0], issued)
        self.forecast("unknown", [0.0, 0.0, 0.0, 0.0], issued)
        self.forecast("unchecked", [0.1, 0.2, 0.3, 0.4], issued)
        self.forecast("pending", [0.1, 0.2, 0.3, 0.4], NOW - timedelta(days=1))
        self.evaluation("before-correction", "positive", "no", NOW - timedelta(days=2))
        self.evaluation("corrected", "positive", "yes", NOW - timedelta(days=1), supersedes="before-correction")
        self.evaluation("future-correction", "positive", "no", NOW + timedelta(seconds=1), supersedes="corrected")
        self.evaluation("negative-3", "negative", "no", NOW)
        self.evaluation("unknown-3", "unknown", "unknown", NOW)
        self.evaluation("unchecked-3", "unchecked", "yes", NOW + timedelta(seconds=1))

        result = forecast_diagnostics(self.ledger, NOW)
        short, five, ten, twenty = result["horizons"]
        self.assertEqual([short[field] for field in ("due", "scored", "unknown", "unchecked", "yes", "no")],
                         [4, 2, 1, 1, 1, 1])
        self.assertEqual(short["coverage"], 0.5)
        self.assertEqual(short["brier"], 0.64)
        self.assertEqual(short["baseline_brier"], 0.25)
        self.assertAlmostEqual(short["log_loss"], 1.60943791)
        self.assertEqual(short["calibration"][0],
                         {"from": 0.0, "through": 0.2, "count": 1, "mean_probability": 0.2, "observed_rate": 1.0})
        self.assertEqual(five["coverage"], 0.0)
        self.assertIsNone(ten["coverage"])
        self.assertEqual(twenty["calibration"], [])

    def test_one_class_and_dedicated_publication(self):
        self.forecast("positive", [0.0, 0.2, 0.3, 0.4], NOW - timedelta(days=6))
        self.evaluation("positive-3", "positive", "yes", NOW)
        patch = Ledger(self.ledger.output, self.root / "stats")
        result = forecast_diagnostics(patch, NOW)
        self.assertEqual(result["horizons"][0]["brier"], 1.0)
        self.assertGreater(result["horizons"][0]["log_loss"], 0)
        published = Ledger(self.root / "published")
        with self.assertRaisesRegex(ValueError, "Unexpected file"):
            apply_delta(published, patch.output, "analyze", NOW)
        apply_delta(published, patch.output, "statistics", NOW)
        self.assertEqual(published.get("forecast-diagnostics", result["id"]), result)
        self.assertIn("Valószínűségi diagnosztika", report(published))
