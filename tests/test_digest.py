import ast
import tempfile
import unittest
from datetime import date
from pathlib import Path

from adam import digest
from adam.claims import check
from adam.core import ROOT, Ledger


def item(country, first, last, first_year=2000, last_year=2010, metric="Mutató", unit="%"):
    return {"country": country, "metric": metric, "unit": unit, "first_year": first_year,
            "last_year": last_year, "first_value": first, "last_value": last}


def stats(counts, models=100, last="2026-11-20", flop=1e20, parameters=1e8):
    return {"models": models, "last_publication_date": last,
            "release_counts_by_year": {str(year): count for year, count in counts.items()},
            "estimates": {"training_compute_flop": {"confident_median": flop},
                          "parameters": {"confident_median": parameters}}}


class DigestTests(unittest.TestCase):
    def test_series_change_reports_absolute_relative_and_compound_growth(self):
        row = digest.series_change(item("HUN", 40.0, 80.0))
        self.assertEqual((row["change"], row["change_per_year"], row["relative_change_pct"], row["cagr_pct"]),
                         (40.0, 4.0, 100.0, 7.18))
        decline = digest.series_change(item("HUN", 80.0, 40.0))
        self.assertEqual((decline["change"], decline["relative_change_pct"]), (-40.0, -50.0))

    def test_growth_rates_are_omitted_when_they_are_undefined(self):
        zero = digest.series_change(item("HUN", 0.0, 5.0))
        self.assertEqual((zero["relative_change_pct"], zero["cagr_pct"]), (None, None))
        single = digest.series_change(item("HUN", 3.0, 4.0, first_year=2010, last_year=2010))
        self.assertEqual((single["change_per_year"], single["cagr_pct"]), (None, None))

    def test_country_gaps_compare_only_series_with_the_same_metric_and_years(self):
        rows = [digest.series_change(row) for row in (
            item("GBR", 80.0, 90.0), item("HUN", 30.0, 85.0), item("KEN", 5.0, 6.0, last_year=2020),
            item("HUN", 1.0, 2.0, metric="Más"))]
        gaps = digest.country_gaps(rows)
        self.assertEqual(len(gaps), 1)
        self.assertEqual((gaps[0]["countries"], gaps[0]["gap_first"], gaps[0]["gap_last"], gaps[0]["gap_trend"]),
                         (["GBR", "HUN"], 50.0, 5.0, "szűkült"))

    def test_epoch_cohort_changes_use_complete_years_and_flag_the_partial_one(self):
        counts = {2022: 100, 2023: 110, 2024: 200, 2025: 100, 2026: 50}
        row = digest.cohort_changes("all", stats(counts), date(2026, 11, 29))
        self.assertEqual((row["last_complete_year"], row["releases_in_2024"], row["releases_in_2025"],
                          row["change_pct_from_2024_to_2025"]), (2025, 200, 100, -50.0))
        self.assertEqual((row["median_releases_2022_to_2025"], row["releases_in_2026_partial_year"],
                          row["days_since_last_release"]), (105, 50, 9))

    def test_snapshot_diff_and_previous_snapshot_lookup(self):
        with tempfile.TemporaryDirectory() as folder:
            ledger = Ledger(Path(folder))
            for day, models, flop in (("2026-09-01", 90, 1e20), ("2026-10-01", 95, 2e20)):
                ledger.put("ai-baselines", f"b-{day}", {"snapshot_date": day, "cohorts": {
                    "all": stats({2025: 1}, models=models, last=day, flop=flop)}})
            previous = digest.previous_snapshot(ledger, "2026-11-01")
            self.assertEqual(previous["snapshot_date"], "2026-10-01")
            self.assertIsNone(digest.previous_snapshot(ledger, "2026-09-01"))
            current = {"snapshot_date": "2026-11-01", "cohorts": {"all": stats({2025: 1}, models=100, flop=3e20)}}
            diff = digest.snapshot_diff(current, previous)
            self.assertEqual(diff["cohorts"]["all"]["models_added"], 5)
            self.assertEqual(diff["cohorts"]["all"]["training_compute_flop_confident_median_change_pct"], 50.0)

    def test_nothing_to_report_gives_an_empty_digest(self):
        self.assertEqual(digest.build([], None, None), {})

    def test_numbers_in_the_digest_support_the_models_wording_in_the_claim_check(self):
        built = digest.build([{"statistics": [item("HUN", 80.0, 40.0)]}])
        text = ["A mutató 50%-kal, 40 százalékpontot csökkent, évente 4 pontot, vagyis -50,0%"]
        self.assertEqual(check(text, {"deterministic_changes": built})["unsupported"], [])

    def test_module_is_arithmetic_only(self):
        tree = ast.parse((ROOT / "adam" / "digest.py").read_text(encoding="utf-8"))
        modules = {node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
        self.assertEqual(modules, {"collections", "datetime", "statistics"})
        source = (ROOT / "adam" / "digest.py").read_text(encoding="utf-8")
        self.assertNotIn("ModelClient", source)
        self.assertNotIn(".call(", source)


if __name__ == "__main__":
    unittest.main()
