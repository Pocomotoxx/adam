import csv
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

from adam.core import Ledger, instant
from adam.epoch import (
    COHORT_FILES,
    FIELDS,
    baseline_context,
    build_baseline,
    publish_baseline,
)
from adam.pipeline import Pipeline
from adam.report import report

NOW = instant("2030-06-01T07:00:00Z")


def model(name="First model", **fields):
    return {
        "Model": name, "Organization": "Test Lab", "Publication date": "2029-01-02",
        "Domain": "Language,Vision", "Confidence": "Confident",
        "Training compute (FLOP)": "1e23", "Parameters": "1200", **fields,
    }


class EpochTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        shared = model()
        for cohort in COHORT_FILES:
            self.write(cohort, [shared])
        self.ledger = Ledger(self.root / "state")

    def write(self, group, rows):
        with (self.root / COHORT_FILES[group]).open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.DictWriter(stream, sorted(FIELDS))
            writer.writeheader()
            writer.writerows(rows)

    def test_reconciles_overlapping_cohorts_and_marks_missing_values(self):
        undated = model("Second", **{"Publication date": "", "Confidence": "", "Training compute (FLOP)": ""})
        self.write("all", [model(), model(), undated])
        self.write("large_scale", [model(), model("Large-only", Confidence="Speculative")])
        baseline = build_baseline(self.root, NOW.date())
        self.assertEqual(baseline["distinct_records_across_files"], 3)
        all_models = baseline["cohorts"]["all"]
        self.assertEqual(all_models["input_rows"], 3)
        self.assertEqual(all_models["duplicate_rows"], 1)
        self.assertEqual(all_models["without_publication_date"], 1)
        self.assertEqual(all_models["release_counts_by_year"], {"2029": 1})
        self.assertEqual(all_models["estimates"]["training_compute_flop"]["available_rows"], 1)
        large = baseline["cohorts"]["large_scale"]
        self.assertEqual(large["records_absent_from_all"], 1)
        self.assertEqual(large["estimates"]["training_compute_flop"]["confident_rows"], 1)
        self.assertEqual(large["confidence"]["Speculative"], 1)

    def test_rejects_conflicting_duplicate_invalid_value_and_future_release(self):
        for rows, expected in (
            ([model(), model(Parameters="42")], "Duplicate identity"),
            ([model(Parameters="NaN")], "positive estimate"),
            ([model(**{"Publication date": "2031-01-01"})], "future publication"),
        ):
            with self.subTest(expected=expected), self.assertRaisesRegex(ValueError, expected):
                self.write("all", rows)
                build_baseline(self.root, NOW.date())

    def test_publishes_snapshot_once_and_only_exposes_it_after_intake(self):
        baseline = build_baseline(self.root, date(2030, 6, 1))
        publish_baseline(self.ledger, baseline, NOW - timedelta(days=1))
        self.assertIsNone(baseline_context(self.ledger, baseline, NOW))
        publish_baseline(self.ledger, baseline, NOW)
        publish_baseline(self.ledger, baseline, NOW + timedelta(hours=1))
        self.assertEqual(len(self.ledger.records("ai-baselines")), 1)
        self.assertIsNone(baseline_context(self.ledger, baseline, NOW - timedelta(seconds=1)))
        self.assertEqual(baseline_context(self.ledger, baseline, NOW)["cohorts"]["all"]["models"], 1)
        self.assertIn("Epoch AI modelladatok", report(self.ledger))

    def test_ai_analyst_can_cite_snapshot_without_feed_forecast(self):
        class Analyst:
            name = "test-model"
            provider = "custom"
            seen = []

            def call(self, role, data):
                if role != "analyst":
                    raise AssertionError(role)
                Analyst.seen.append(data)
                return {"conclusion": "Egy modell szerepel a történeti mintában.",
                        "uncertainty": "Kicsi a minta.",
                        "evidence_ids": [data["epoch_ai_baseline"]["id"]]}

        baseline = build_baseline(self.root, NOW.date())
        pipeline = Pipeline(self.ledger, {"sources": [], "epoch_ai_baseline": baseline},
                            {"version": "test"}, Analyst(), [])
        pipeline.collect(NOW)
        pipeline.analyze_topic("2030-06-01", "technology", NOW, {}, {})
        pipeline.analyze_topic("2030-06-01", "ai", NOW, {}, {})
        (analysis,) = self.ledger.records("analyses")
        self.assertEqual(analysis["topic"], "ai")
        self.assertEqual(analysis["dataset_ids"], analysis["evidence_ids"])
        self.assertEqual(analysis["forecast_status"], "historical_only")
        self.assertEqual(self.ledger.records("forecasts"), [])
        facts = Analyst.seen[0]["deterministic_changes"]["epoch_ai"]
        self.assertEqual(facts, analysis["deterministic_changes"]["epoch_ai"])
        self.assertEqual([cohort["cohort"] for cohort in facts["cohorts"]][0], "all")
        self.assertNotIn("changes_since_previous_snapshot", facts)


if __name__ == "__main__":
    unittest.main()
