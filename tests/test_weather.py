import ast
import math
import tempfile
import unittest
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from adam import weather
from adam.core import ROOT

ISSUED = datetime(2026, 12, 1, 8, 0, tzinfo=UTC)


def temperature(day):
    noise = ((day.year * 37 + day.timetuple().tm_yday * 11) % 9) - 4
    return round(10 + 12 * math.sin(2 * math.pi * (day.timetuple().tm_yday - 110) / 365) + noise, 1)


def precipitation(day):
    return 2.0 if (day.year * 7 + day.timetuple().tm_yday * 3) % 5 == 0 else 0.0


def payload(days, hide_after=None, shift=0.0):
    return {"daily": {
        "time": [day.isoformat() for day in days],
        "temperature_2m_max": [None if hide_after and day > hide_after else round(temperature(day) + shift, 1)
                               for day in days],
        "precipitation_sum": [None if hide_after and day > hide_after else precipitation(day) for day in days]}}


def make_loader(today, calls=None):
    def loader(url):
        if calls is not None:
            calls.append(url)
        query = {key: value[0] for key, value in parse_qs(urlsplit(url).query).items()}
        if "start_date" in query:
            start, end = date.fromisoformat(query["start_date"]), date.fromisoformat(query["end_date"])
            days = [start + timedelta(days=offset) for offset in range((end - start).days + 1)]
            return payload(days, hide_after=today - timedelta(days=5)), "archive-sha"
        days = [today + timedelta(days=offset) for offset in range(int(query["forecast_days"]))]
        return payload(days, shift=1.5), "forecast-sha"
    return loader


class WeatherTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.ledger = weather.LabLedger(Path(self.folder.name))
        self.today = weather.local_today(ISSUED)

    def test_climatology_gives_ordered_thresholds_with_matching_base_rates(self):
        days = [date(1991, 1, 1) + timedelta(days=offset) for offset in range(10957)]
        table = weather.climatology_table(weather.daily_series(payload(days)))
        self.assertEqual(len(table), 366)
        for entry in table.values():
            self.assertEqual(entry["thresholds"], sorted(entry["thresholds"]))
            self.assertGreaterEqual(entry["samples"], 100)
            for rate, target in zip(entry["p_exceed"], (0.75, 0.5, 0.25), strict=True):
                self.assertAlmostEqual(rate, target, delta=0.15)  # coarse test data, thresholds rounded to 0.5

    def test_issue_creates_the_expected_questions_once_per_day(self):
        loader = make_loader(self.today)
        self.assertEqual(weather.issue(self.ledger, loader, ISSUED), 16)
        self.assertEqual(weather.issue(self.ledger, loader, ISSUED + timedelta(hours=3)), 0)
        questions = self.ledger.records("weather-questions")
        self.assertEqual(sorted({item["horizon"] for item in questions}), [3, 5, 10, 20])
        self.assertEqual(sum(item["variable"] == "rain" for item in questions), 4)
        for item in questions:
            self.assertEqual(date.fromisoformat(item["target_date"]), self.today + timedelta(days=item["horizon"]))
            self.assertEqual(item["nwp"] is None, item["horizon"] == 20)
            self.assertTrue(0 < item["climatology_probability"] < 1)
        self.assertEqual(self.ledger.get("weather-snapshots", self.today.isoformat())["source_sha256"], "forecast-sha")
        self.assertEqual(self.ledger.get("weather-climatology", weather.CLIMATOLOGY_KEY)["source_sha256"], "archive-sha")

    def test_the_climatology_is_fetched_only_once(self):
        calls = []
        loader = make_loader(self.today, calls)
        weather.issue(self.ledger, loader, ISSUED)
        weather.issue(self.ledger, loader, ISSUED + timedelta(days=1))
        self.assertEqual(len([url for url in calls if "archive-api" in url]), 1)

    def test_questions_resolve_only_after_the_era5_delay_and_only_once(self):
        weather.issue(self.ledger, make_loader(self.today), ISSUED)
        early = ISSUED + timedelta(days=3)
        self.assertEqual(weather.resolve(self.ledger, make_loader(weather.local_today(early)), early), 0)
        later = ISSUED + timedelta(days=8)  # the 3 day questions are now five days old
        loader = make_loader(weather.local_today(later))
        self.assertEqual(weather.resolve(self.ledger, loader, later), 4)
        self.assertEqual(weather.resolve(self.ledger, loader, later), 0)
        by_id = {item["id"]: item for item in self.ledger.records("weather-questions")}
        for outcome in self.ledger.records("weather-resolutions"):
            question = by_id[outcome["id"]]
            expected = temperature(date.fromisoformat(question["target_date"]))
            self.assertEqual(outcome["observed_tmax"], expected)
            if question["variable"] == "tmax":
                self.assertEqual(outcome["outcome"], int(expected > question["threshold"]))

    def test_scores_and_report_show_skill_and_attribution(self):
        weather.issue(self.ledger, make_loader(self.today), ISSUED)
        later = ISSUED + timedelta(days=15)  # the 3, 5 and 10 day questions are resolvable
        weather.resolve(self.ledger, make_loader(weather.local_today(later)), later)
        rows = weather.scores(self.ledger)
        self.assertEqual({(row["variable"], row["horizon"]) for row in rows},
                         {(variable, horizon) for variable in ("tmax", "rain") for horizon in (3, 5, 10)})
        row = next(item for item in rows if item["variable"] == "tmax" and item["horizon"] == 3)
        self.assertEqual((row["resolved"], row["paired"]), (3, 3))
        self.assertIsNotNone(row["nwp_skill"])
        text = weather.report(self.ledger, later)
        self.assertIn("ADAM időjárás-tesztpad (Budapest)", text)
        self.assertIn("Open-Meteo.com (CC BY 4.0", text)
        self.assertIn("| napi maximum | 3 nap | 3 |", text)

    def test_error_scale_uses_the_prior_then_the_recent_rmse(self):
        def question(index, forecast):
            return {"id": f"q{index}", "variable": "tmax", "horizon": 3, "target_date": f"2026-01-{index + 1:02d}",
                    "nwp": {"value": forecast}}

        questions = [question(index, 10.0) for index in range(25)]
        outcomes = [{"id": f"q{index}", "resolved_at": "2026-03-01T00:00:00+00:00", "observed_tmax": 12.0}
                    for index in range(25)]
        now = datetime(2026, 3, 2, tzinfo=UTC)
        self.assertEqual(weather.sigma(questions, outcomes[:10], 3, now), weather.SIGMA_PRIOR[3])
        self.assertEqual(weather.sigma(questions, outcomes, 3, now), 2.0)
        self.assertEqual(weather.sigma(questions, outcomes, 3, datetime(2026, 2, 1, tzinfo=UTC)),
                         weather.SIGMA_PRIOR[3])

    def test_only_open_meteo_over_https_can_be_fetched_and_only_lab_records_can_be_stored(self):
        for url in ("http://api.open-meteo.com/v1/forecast", "https://example.com/data"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                weather.fetch(url)
        with self.assertRaises(ValueError):
            self.ledger.put("analyses", "x", {})
        self.assertAlmostEqual(weather.normal_cdf(0), 0.5)
        self.assertLess(weather.rain_probability_from_forecast(0), weather.rain_probability_from_forecast(5))

    def test_the_report_file_is_rewritten_only_when_more_than_the_timestamp_changes(self):
        path = Path(self.folder.name) / "README.md"
        weather.write_if_changed(path, "# A\n\nKészült: 1\n")
        weather.write_if_changed(path, "# A\n\nKészült: 2\n")
        self.assertIn("Készült: 1", path.read_text(encoding="utf-8"))
        weather.write_if_changed(path, "# B\n\nKészült: 3\n")
        self.assertIn("# B", path.read_text(encoding="utf-8"))

    def test_module_is_standard_library_only_and_isolated_from_the_pipeline(self):
        source = (ROOT / "adam" / "weather.py").read_text(encoding="utf-8")
        tree = ast.parse(source)
        modules = {node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
        modules |= {alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names}
        self.assertEqual(modules, {"argparse", "hashlib", "json", "math", "sys", "datetime", "pathlib",
                                   "statistics", "urllib.error", "urllib.parse", "urllib.request", "zoneinfo", "core"})
        self.assertNotIn("ModelClient", source)
        for path in (ROOT / "adam").glob("*.py"):
            if path.name == "weather.py":
                continue
            imports = {node.module or "" for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
                       if isinstance(node, ast.ImportFrom)}
            self.assertNotIn("weather", imports, path.name)


if __name__ == "__main__":
    unittest.main()
