import ast
import json
import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path

from adam import observer
from adam.core import ROOT

NOW = datetime(2026, 12, 6, 12, 0, tzinfo=UTC)
FORECAST = "a" * 32


def write(state, kind, name, data):
    path = Path(state) / "records" / kind / f"{name}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"id": name, **data}), encoding="utf-8")


def build_ledger(state):
    write(state, "collections", "2026-12-05", {"source_status": {"github": {"state": "error"}}})
    for topic, status in (("technology", FORECAST), ("ai", "abstained"), ("economy", "invalid_event")):
        write(state, "analyses", f"2026-12-05-{topic}", {
            "slot": "2026-12-05", "topic": topic, "forecast_status": status, "analyzed_at": "2026-12-05T08:00:00+00:00",
            "model": "m", "model_provider": "p"})
    write(state, "forecasts", FORECAST, {"topic": "technology", "issued_at": "2026-12-05T08:00:00+00:00"})
    write(state, "evaluations", "e1", {"forecast_id": FORECAST, "horizon_days": 3, "outcome": "yes", "brier": 0.04,
                                       "baseline_brier": 0.25, "supersedes": None, "evidence": {}})
    write(state, "evaluations", "e2", {"forecast_id": FORECAST, "horizon_days": 5, "outcome": "unknown",
                                       "brier": None, "baseline_brier": None, "supersedes": None,
                                       "evidence": {"reason": "insufficient_evidence"}})
    write(state, "observations", "o1", {"source_id": "github", "observed_at": "2026-12-05T08:00:00+00:00",
                                        "published_through": "2026-11-01T00:00:00+00:00"})


class ObserverTests(unittest.TestCase):
    def test_failure_log_lines_are_grouped_by_reason_without_message_text(self):
        log = "\n".join([
            "analyze\tRun x\t2026Z Analysis pending for 2026-12-05-ai: http_429",
            "analyze\tRun x\t2026Z Analysis pending for 2026-12-05-ai: http_429",
            "Analysis pending for 2026-12-05-society: Model text failed publication rules (too_long 968>900)",
            "Analysis pending for 2026-12-05-economy: Unknown or missing evidence (1 of 2 ids unknown, 10 permitted)",
            "Analysis pending for 2026-12-05-economy: Unknown or missing evidence (empty list)",
            "Hibaanalízis pótlásra vár: incomplete_response",
            "Analysis pending for 2026-12-05-nonsense: http_500",
        ])
        attempts = observer.parse_failures(log)
        self.assertEqual(len(attempts), 6)
        self.assertEqual({reason for _, _, reason in attempts}, {
            "http_429", "publication_rules:too_long", "evidence_ids:unknown", "evidence_ids:empty",
            "incomplete_response"})

    def test_summary_reports_funnel_scores_and_flags_from_a_ledger(self):
        with tempfile.TemporaryDirectory() as folder:
            build_ledger(folder)
            runs = [{"createdAt": "2026-12-05T01:00:00Z", "conclusion": "success", "event": "schedule"},
                    {"createdAt": "2026-12-05T02:00:00Z", "conclusion": "failure", "event": "schedule"},
                    {"createdAt": "2026-10-01T02:00:00Z", "conclusion": "failure", "event": "schedule"}]
            summary = observer.summarize(folder, runs, "Analysis pending for 2026-12-05-ai: http_429", NOW, 7, 30)
            self.assertEqual(summary["runs"]["total"], 2)
            self.assertEqual(summary["completeness"], {"expected": 4, "done": 3, "slots": ["2026-12-05"]})
            self.assertEqual(summary["topics"]["technology"]["funnel"], {"issued": 1})
            self.assertEqual(summary["outcomes"], {"yes": 1, "unknown": 1})
            self.assertEqual(summary["unknown_reasons"], {"insufficient_evidence": 1})
            first = next(row for row in summary["scorecard"] if (row["topic"], row["horizon"]) == ("technology", 3))
            self.assertEqual((first["scored"], first["brier"], first["baseline"]), (1, 0.04, 0.25))
            self.assertEqual(summary["sources"][0]["error_days"], 1)
            text = " ".join(summary["flags"])
            for expected in ("1/2 arányban", "3/4", "http_429", "github forrás", "30 pontozott"):
                self.assertIn(expected, text)
            report = observer.render(summary)
            self.assertIn("## Észrevételek", report)
            self.assertIn("| technológia | 1 | 1 | issued 1 |", report)

    def test_empty_ledger_still_produces_a_report(self):
        with tempfile.TemporaryDirectory() as folder:
            report = observer.render(observer.summarize(folder, [], "", NOW, 7, 30))
            self.assertIn("Még nincs esedékes értékelés.", report)

    def test_observer_never_writes_to_the_ledger(self):
        with tempfile.TemporaryDirectory() as folder:
            build_ledger(folder)
            before = sorted((path, path.read_bytes()) for path in Path(folder).rglob("*") if path.is_file())
            observer.render(observer.summarize(folder, [], "", NOW, 7, 30))
            after = sorted((path, path.read_bytes()) for path in Path(folder).rglob("*") if path.is_file())
            self.assertEqual(before, after)

    def test_pipeline_modules_do_not_depend_on_the_observer_and_it_calls_no_model(self):
        for path in (ROOT / "adam").glob("*.py"):
            if path.name == "observer.py":
                continue
            names = {alias.name for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
                     if isinstance(node, ast.Import) for alias in node.names}
            names |= {node.module or "" for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
                      if isinstance(node, ast.ImportFrom)}
            self.assertFalse(any("observer" in name for name in names), path.name)
        tree = ast.parse((ROOT / "adam" / "observer.py").read_text(encoding="utf-8"))
        imported = {node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
        self.assertTrue(imported <= {"core", "collections", "datetime", "html", "pathlib"} | {None}, imported)
        self.assertFalse(any(isinstance(node, ast.Import) and any(alias.name in {"urllib", "http"}
                                                                  for alias in node.names)
                             for node in ast.walk(tree)))


class PublicTextSafetyTests(unittest.TestCase):
    def test_model_text_is_defanged_before_it_reaches_the_public_issue(self):
        out = observer.neutral("Lásd @torvalds, [ide](//kártékony) és www.pelda.hu *dőlt* `kód`\nmásodik sor")
        self.assertNotIn("@torvalds", out)          # the mention cannot ping anyone
        self.assertIn("@​", out)
        self.assertIn("\\[ide\\]", out)             # the escaped brackets cannot form a link
        self.assertIn("www.​", out)            # the bare link does not autolink
        self.assertNotIn("*dőlt*", out)
        self.assertNotIn("`kód`", out)
        self.assertNotIn("\n", out)                 # newlines collapse so nothing breaks the layout

    def test_hex_identifiers_are_still_shortened(self):
        self.assertIn("#aaaaaaaa", observer.neutral("a" * 32))


class OutlookRateTests(unittest.TestCase):
    def forecast_with_scored_eval(self, folder, checked_at):
        write(folder, "forecasts", FORECAST, {"topic": "technology", "issued_at": "2026-12-05T08:00:00+00:00"})
        write(folder, "evaluations", "e1", {"forecast_id": FORECAST, "horizon_days": 3, "outcome": "yes",
                                            "brier": 0.04, "baseline_brier": 0.25, "supersedes": None,
                                            "evidence": {}, "checked_at": checked_at})

    def test_days_to_minimum_counts_cases_scored_in_the_window(self):
        with tempfile.TemporaryDirectory() as folder:
            self.forecast_with_scored_eval(folder, "2026-12-05T09:00:00+00:00")
            days_to = observer.summarize(folder, [], "", NOW, 7, 30)["outlook"]["days_to_minimum"]
            self.assertIsNotNone(days_to["technology"])

    def test_a_case_scored_before_the_window_does_not_set_a_pace(self):
        with tempfile.TemporaryDirectory() as folder:
            self.forecast_with_scored_eval(folder, "2026-12-05T09:00:00+00:00")
            # Window of one day starts after the eval was checked, so throughput is zero.
            days_to = observer.summarize(folder, [], "", NOW, 1, 30)["outlook"]["days_to_minimum"]
            self.assertIsNone(days_to["technology"])


class KenoPicksTests(unittest.TestCase):
    """M5: the Keno report shows the model's own top-ten selections, so a model that never ranks
    the numbers (uniform probabilities collapse to a constant 1–10) is visible at a glance."""

    def build(self, folder, top10_by_forecast):
        for name, top10 in top10_by_forecast.items():
            write(folder, "keno-forecasts", name,
                  {"model": {"model": "lab/grok"}, "top10": top10, "status": "valid"})
        for index, name in enumerate(top10_by_forecast):
            write(folder, "keno-evaluations", f"e{index}", {
                "forecast_id": name, "supersedes": None, "live": True, "variant": "a", "series": "s1",
                "date": f"2026-12-{10 + index:02d}", "brier": 0.19, "deviation": 0.0, "top10_hits": 2})

    def test_a_model_that_always_picks_one_to_ten_shows_a_single_constant_set(self):
        with tempfile.TemporaryDirectory() as folder:
            self.build(folder, {"f1": list(range(1, 11)), "f2": list(range(1, 11))})
            summary = observer.keno_summary(folder)
            self.assertEqual(summary["rows"][0]["picks"], {"distinct": 1, "common": list(range(1, 11))})
            report = "\n".join(observer.render_keno(summary))
            self.assertIn("Top-10 tippek (eltérő · jellemző)", report)
            self.assertIn("1× · 1–10", report)

    def test_distinct_top_ten_sets_are_counted(self):
        with tempfile.TemporaryDirectory() as folder:
            self.build(folder, {"f1": list(range(1, 11)), "f2": [2, 5, 7, 9, 11, 20, 33, 41, 60, 77]})
            summary = observer.keno_summary(folder)
            self.assertEqual(summary["rows"][0]["picks"]["distinct"], 2)


if __name__ == "__main__":
    unittest.main()
