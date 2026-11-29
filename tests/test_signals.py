import ast
import json
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path

from adam import observer, signals
from adam.core import ROOT

START = datetime(2026, 1, 1, tzinfo=UTC)
NOW = START + timedelta(days=200)


def iso(days):
    return (START + timedelta(days=days)).isoformat()


def forecast(index, source="github", model=0.5, topic_rate=0.5):
    return {"id": f"f{index}", "topic": "technology", "issued_at": iso(index),
            "event": {"source_id": source, "subject": f"S{index}", "marker": "released"},
            "probabilities": {str(day): model for day in (3, 5, 10, 20)},
            "baseline": {str(day): topic_rate for day in (3, 5, 10, 20)}}


def evaluation(index, outcome, day=3, checked=None):
    return {"id": f"e{index}-{day}", "forecast_id": f"f{index}", "horizon_days": day, "outcome": outcome,
            "checked_at": iso(index + day) if checked is None else iso(checked), "supersedes": None,
            "brier": 0.0, "baseline_brier": 0.0, "evidence": {}}


class SignalTests(unittest.TestCase):
    def test_reference_equals_the_topic_rate_without_source_history(self):
        rows = signals.walk_forward([forecast(0)], [evaluation(0, "yes")])
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["reference"], 0.5)
        self.assertEqual((rows[0]["source_history"], rows[0]["outcome"]), (0, 1))

    def test_reference_shrinks_toward_the_source_rate_using_only_outcomes_known_at_issue(self):
        forecasts = [forecast(index) for index in range(7)]
        outcomes = ["yes", "yes", "no", "yes", "no", "no", "yes"]
        evaluations = [evaluation(index, value) for index, value in enumerate(outcomes)]
        rows = {row["forecast_id"]: row for row in signals.walk_forward(forecasts, evaluations)}
        self.assertEqual(rows["f6"]["source_history"], 4)  # f0..f3 are checked by day 6
        expected = (3 + signals.PRIOR_STRENGTH * 0.5) / (4 + signals.PRIOR_STRENGTH)
        self.assertAlmostEqual(rows["f6"]["reference"], expected)
        self.assertEqual(rows["f4"]["source_history"], 2)  # only f0 and f1 are checked by day 4

    def test_other_sources_and_unknown_outcomes_do_not_leak_into_the_reference(self):
        forecasts = [forecast(0, source="openai"), forecast(1, source="openai"), forecast(5, source="github")]
        evaluations = [evaluation(0, "yes"), evaluation(1, "unknown"), evaluation(5, "no")]
        rows = signals.walk_forward(forecasts, evaluations)
        github = next(row for row in rows if row["forecast_id"] == "f5")
        self.assertEqual((github["source_history"], github["reference"]), (0, 0.5))

    def test_blend_is_the_mean_of_model_and_reference(self):
        row = signals.walk_forward([forecast(0, model=0.9, topic_rate=0.3)], [evaluation(0, "no")])[0]
        self.assertAlmostEqual(row["blend"], (0.9 + 0.3) / 2)

    def test_bootstrap_is_deterministic_and_waits_for_enough_forecasts(self):
        few = signals.walk_forward([forecast(i) for i in range(5)], [evaluation(i, "no") for i in range(5)])
        self.assertIsNone(signals.bootstrap_interval(few, "reference"))
        many = signals.walk_forward([forecast(i, model=0.8) for i in range(30)],
                                    [evaluation(i, "yes" if i % 3 else "no") for i in range(30)])
        first = signals.bootstrap_interval(many, "reference")
        self.assertEqual(first, signals.bootstrap_interval(many, "reference"))
        self.assertLessEqual(first[0], first[1])

    def test_summary_reports_scores_horizons_and_reliability_bins(self):
        forecasts = [forecast(i, model=0.9 if i % 2 else 0.1) for i in range(12)]
        evaluations = [evaluation(i, "yes" if i % 2 else "no", day) for i in range(12) for day in (3, 5)]
        summary = signals.summarize(signals.walk_forward(forecasts, evaluations))
        self.assertEqual(summary["overall"]["n"], 24)
        self.assertEqual(summary["by_horizon"][3]["n"], 12)
        self.assertEqual(summary["by_horizon"][20]["n"], 0)
        self.assertLess(summary["overall"]["model"], summary["overall"]["reference"])
        self.assertEqual(sum(row["n"] for row in summary["reliability"]), 24)

    def test_module_is_standard_library_only_and_the_pipeline_does_not_use_it(self):
        tree = ast.parse((ROOT / "adam" / "signals.py").read_text(encoding="utf-8"))
        modules = {node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
        modules |= {alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names}
        self.assertEqual(modules, {"random", "core"})
        for path in (ROOT / "adam").glob("*.py"):
            if path.name in {"signals.py", "observer.py"}:
                continue
            imports = {node.module or "" for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
                       if isinstance(node, ast.ImportFrom)}
            self.assertNotIn("signals", imports, path.name)


def write(state, kind, name, data):
    path = Path(state) / "records" / kind / f"{name}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"id": name, **data}), encoding="utf-8")


class ObserverShadowTests(unittest.TestCase):
    def test_report_flags_a_model_that_is_clearly_worse_than_the_reference(self):
        with tempfile.TemporaryDirectory() as folder:
            write(folder, "collections", "2026-07-18", {"source_status": {}})
            for index in range(16):
                item = forecast(index + 180, model=0.9, topic_rate=0.1)
                write(folder, "forecasts", item["id"], {key: value for key, value in item.items() if key != "id"})
                for day in (3, 5):
                    record = evaluation(index + 180, "no", day)
                    write(folder, "evaluations", record["id"], {key: value for key, value in record.items()
                                                                 if key != "id"} | {"brier": 0.81, "baseline_brier": 0.01})
            summary = observer.summarize(folder, [], "", NOW, 30, 30)
            self.assertEqual(summary["shadow"]["overall"]["n"], 32)
            self.assertTrue(any("szignifikánsan rosszabb" in item for item in summary["flags"]))
            report = observer.render(summary)
            self.assertIn("## Árnyék-referencia", report)
            self.assertIn("| összes | 32 | 16 |", report)

    def test_report_survives_incomplete_forecast_records(self):
        with tempfile.TemporaryDirectory() as folder:
            write(folder, "forecasts", "f1", {"topic": "technology", "issued_at": iso(1)})
            write(folder, "evaluations", "e1", {"forecast_id": "f1", "horizon_days": 3, "outcome": "yes",
                                                "brier": 0.1, "baseline_brier": 0.2, "supersedes": None,
                                                "checked_at": iso(4), "evidence": {}})
            summary = observer.summarize(folder, [], "", NOW, 30, 30)
            self.assertIsNone(summary["shadow"])
            self.assertIn("## Észrevételek", observer.render(summary))


if __name__ == "__main__":
    unittest.main()
