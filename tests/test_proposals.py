import ast
import tempfile
import unittest
from datetime import UTC, datetime, timedelta

from adam.core import ROOT, Ledger
from adam.learning import verified_cases
from adam.proposals import propose, render

START = datetime(2026, 1, 1, tzinfo=UTC)


def iso(days):
    return (START + timedelta(days=days)).isoformat()


def add_forecast(ledger, index, outcomes=None, topic="technology"):
    """One forecast issued on day `index`, scored at the 3 and 5 day horizons."""
    key = f"f{index}"
    ledger.put("analyses", f"2026-01-{index + 1:02d}-{topic}", {
        "slot": f"2026-01-{index + 1:02d}", "topic": topic, "conclusion": "A fejlesztések gyorsulnak.",
        "uncertainty": "Az időzítés bizonytalan.", "analyzed_at": iso(index), "evidence_ids": ["o1"]})
    ledger.put("observations", "o1", {"source_id": "github", "observed_at": iso(0),
                                       "published_through": iso(0)})
    ledger.put("forecasts", key, {
        "topic": topic, "analysis_id": f"2026-01-{index + 1:02d}-{topic}", "issued_at": iso(index),
        "event": {"source_id": "github", "subject": f"Projekt {index}", "marker": "released"},
        "probabilities": {"3": 0.2, "5": 0.3, "10": 0.4, "20": 0.5}, "evidence_ids": ["o1"],
        "deadlines": {str(day): iso(index + day) for day in (3, 5, 10, 20)}})
    for day, outcome in (outcomes or {3: "no", 5: "yes"}).items():
        ledger.put("evaluations", f"{key}-d{day}", {
            "forecast_id": key, "horizon_days": day, "outcome": outcome, "supersedes": None,
            "evidence": {}, "checked_at": iso(index + day), "deadline": iso(index + day),
            "brier": 0.04 if outcome == "no" else 0.49, "baseline_brier": 0.25})


def ledger_with(count, **options):
    folder = tempfile.TemporaryDirectory()
    ledger = Ledger(folder.name)
    for index in range(count):
        add_forecast(ledger, index, **options)
    return folder, ledger


class ProposalTests(unittest.TestCase):
    def test_few_cases_become_prompt_lessons_that_pass_the_pipeline_checks(self):
        folder, ledger = ledger_with(2)
        with folder:
            result = propose(ledger, [])
            self.assertEqual((result["prompt"], result["holdout"], result["waiting_forecasts"]), (4, 0, 0))
            self.assertTrue(all("lesson" in entry for entry in result["entries"]))
            self.assertEqual(len(verified_cases(ledger, result["entries"])), 4)
            self.assertIn("Projekt 0", result["entries"][0]["lesson"])
            self.assertIn("jobb", result["entries"][0]["lesson"])

    def test_enough_cases_are_split_so_prompts_are_checked_before_holdouts_are_issued(self):
        folder, ledger = ledger_with(10, outcomes={3: "no"})
        with folder:
            result = propose(ledger, [])
            holdout = [entry for entry in result["entries"] if entry["purpose"] == "holdout"]
            prompt = [entry for entry in result["entries"] if entry["purpose"] == "prompt"]
            self.assertEqual((len(prompt), len(holdout)), (4, 3))
            self.assertEqual(result["skipped_forecasts"], 3)
            self.assertTrue(all("evidence_at_issue" in entry for entry in holdout))
            self.assertIn("A kiadáskor ismert elemzés", holdout[0]["evidence_at_issue"])
            self.assertNotIn("nem következett be", holdout[0]["evidence_at_issue"])
            verified_cases(ledger, result["entries"])

    def test_second_run_adds_nothing_and_respects_existing_entries(self):
        folder, ledger = ledger_with(10, outcomes={3: "no"})
        with folder:
            first = propose(ledger, [])["entries"]
            again = propose(ledger, first)
            self.assertEqual(again["entries"], [])
            add_forecast(ledger, 12, outcomes={3: "yes"})
            later = propose(ledger, first)
            self.assertEqual([entry["purpose"] for entry in later["entries"]], ["holdout"])
            verified_cases(ledger, first + later["entries"])

    def test_unknown_outcomes_and_unsafe_text_are_never_proposed(self):
        folder, ledger = ledger_with(1, outcomes={3: "unknown", 5: "yes"})
        with folder:
            self.assertEqual([entry["evaluation_id"] for entry in propose(ledger, [])["entries"]], ["f0-d5"])
        folder, ledger = ledger_with(1, outcomes={3: "unknown"})
        with folder:
            self.assertEqual(propose(ledger, [])["entries"], [])
        folder, ledger = ledger_with(0)
        with folder:
            add_forecast(ledger, 0)
            ledger.put("reviews", "r1", {"evaluation_ids": ["f0-d3"], "suggestion": "Lásd https://x.example"})
            result = propose(ledger, [])
            self.assertEqual([entry["evaluation_id"] for entry in result["entries"]], ["f0-d5"])

    def test_review_suggestion_is_added_to_the_lesson_and_proposals_are_capped(self):
        folder, ledger = ledger_with(3)
        with folder:
            ledger.put("reviews", "r1", {"evaluation_ids": ["f0-d3"], "suggestion": "Tartózkodj kevés bizonyítéknál."})
            result = propose(ledger, [], limit=3)
            self.assertEqual(len(result["entries"]), 3)
            self.assertIn("Tartózkodj kevés bizonyítéknál.", result["entries"][0]["lesson"])
            self.assertIn("Javasolt új példák", render(result))

    def test_pipeline_does_not_depend_on_the_proposer_and_it_calls_no_model(self):
        for path in (ROOT / "adam").glob("*.py"):
            if path.name in {"proposals.py", "__main__.py"}:
                continue
            tree = ast.parse(path.read_text(encoding="utf-8"))
            names = {node.module or "" for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
            self.assertNotIn("proposals", {name.split(".")[-1] for name in names}, path.name)
        tree = ast.parse((ROOT / "adam" / "proposals.py").read_text(encoding="utf-8"))
        imported = {node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
        self.assertFalse(any(name and name.endswith(("pipeline", "harness")) for name in imported))
        source = (ROOT / "adam" / "proposals.py").read_text(encoding="utf-8")
        self.assertNotIn("ModelClient", source)
        self.assertNotIn(".call(", source)


if __name__ == "__main__":
    unittest.main()
