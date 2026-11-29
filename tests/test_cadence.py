import ast
import tempfile
import unittest
from datetime import UTC, datetime, timedelta

from adam import cadence, observer
from adam.core import ROOT

START = datetime(2026, 1, 1, 12, tzinfo=UTC)


def entry(source, title, day):
    return {"source_id": source, "title": title, "published_from": (START + timedelta(days=day)).isoformat()}


def regular(source, title, gap, count):
    return [entry(source, title, gap * index) for index in range(count)]


class CadenceTests(unittest.TestCase):
    def test_titles_become_series_keys_without_numbers_and_months(self):
        self.assertEqual(cadence.template("Federal Reserve issues FOMC statement"),
                         "federal reserve issues fomc statement")
        self.assertEqual(cadence.template("GitHub Enterprise Server 3.23 release candidate"),
                         "github enterprise server release candidate")
        self.assertEqual(cadence.template("Minutes of the FOMC, September 16-17, 2025"), "minutes of the fomc")

    def test_gaps_ignore_identical_instants(self):
        moments = [START, START, START + timedelta(days=2), START + timedelta(days=5)]
        self.assertEqual(cadence.gaps_between(moments), [2.0, 3.0])

    def test_window_probability_is_smoothed_conditional_and_needs_enough_history(self):
        gaps = [42.0, 42.0, 42.0]
        self.assertEqual(cadence.window_probability(gaps, 32, 10), 0.875)
        self.assertEqual(cadence.window_probability(gaps, 32, 5), 0.125)
        self.assertIsNone(cadence.window_probability(gaps, 45, 10))
        self.assertIsNone(cadence.window_probability([42.0, 42.0], 0, 10))

    def test_only_titles_with_enough_dated_occurrences_form_a_series(self):
        entries = regular("fed", "Minutes of the meeting", 42, 4) + regular("fed", "One-off notice", 10, 3)
        entries.append({"source_id": "fed", "title": "Undated Minutes of the meeting", "published_from": None})
        series = cadence.build_series(entries)
        self.assertEqual([(item["template"], len(item["moments"])) for item in series],
                         [("minutes of the meeting", 4)])

    def test_silence_is_judged_against_the_sources_own_longest_gap(self):
        entries = regular("github", "Daily item", 1, 8)
        quiet = cadence.source_health(entries, START + timedelta(days=7 + 6))
        self.assertTrue(quiet[0]["silent"])
        active = cadence.source_health(entries, START + timedelta(days=7 + 1))
        self.assertFalse(active[0]["silent"])
        few = cadence.source_health(regular("github", "Item", 1, 3), START + timedelta(days=30))
        self.assertNotIn("silent", few[0])

    def test_configured_markers_are_matched_to_series(self):
        entries = regular("fed", "Federal Reserve issues FOMC statement", 42, 4)
        sources = [{"id": "fed", "markers": ["fomc statement", "implementation note"]}]
        now = START + timedelta(days=3 * 42 + 32)
        table = cadence.marker_table(cadence.build_series(entries), sources, now)
        self.assertEqual([row["marker"] for row in table], ["fomc statement"])
        self.assertEqual(table[0]["probability"]["10"], 0.875)
        self.assertEqual(table[0]["median_gap_days"], 42.0)

    def test_backtest_walks_forward_and_beats_a_constant_on_a_regular_rhythm(self):
        series = cadence.build_series(regular("fed", "Regular minutes", 7, 8))
        result = cadence.backtest(series)
        self.assertEqual(result["10"]["n"], 5)  # 7 gaps, the first two are only history
        self.assertLess(result["10"]["model_brier"], result["10"]["constant_brier"])
        self.assertEqual(result["3"]["constant_brier"], 0.25)

    def test_analysis_is_deterministic_and_serializable(self):
        entries = regular("fed", "Federal Reserve issues FOMC statement", 42, 5)
        sources = [{"id": "fed", "markers": ["fomc statement"]}]
        first = cadence.analyze(entries, sources, START + timedelta(days=200))
        self.assertEqual(first, cadence.analyze(entries, sources, START + timedelta(days=200)))
        self.assertEqual(set(first), {"generated_at", "sources", "series", "markers", "backtest"})

    def test_module_uses_only_the_standard_library_and_the_pipeline_does_not_import_it(self):
        tree = ast.parse((ROOT / "adam" / "cadence.py").read_text(encoding="utf-8"))
        modules = {node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
        modules |= {alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names}
        self.assertEqual(modules, {"argparse", "json", "re", "collections", "datetime", "pathlib", "statistics",
                                   "core", "evaluation", "feeds"})
        for path in (ROOT / "adam").glob("*.py"):
            if path.name in {"cadence.py", "observer.py"}:
                continue
            imports = {node.module or "" for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
                       if isinstance(node, ast.ImportFrom)}
            self.assertNotIn("cadence", imports, path.name)


class ObserverCadenceTests(unittest.TestCase):
    def test_report_shows_the_cadence_section_and_flags_a_silent_source(self):
        entries = regular("fed", "Federal Reserve issues FOMC statement", 42, 5) + regular("github", "Daily", 1, 8)
        sources = [{"id": "fed", "markers": ["fomc statement"]}, {"id": "github", "markers": []}]
        data = cadence.analyze(entries, sources, START + timedelta(days=7 + 10))
        with tempfile.TemporaryDirectory() as folder:
            summary = observer.summarize(folder, [], "", START + timedelta(days=30), 7, 30, data)
            self.assertTrue(any("github forrás" in item and "csendes" in item for item in summary["flags"]))
            report = observer.render(summary)
            self.assertIn("## Ütemmodell a hírfolyamokra", report)
            self.assertIn("| fed | fomc statement | federal reserve issues fomc statement | 5 |", report)
            self.assertIn("csendes", report)

    def test_missing_or_invalid_cadence_data_is_ignored(self):
        with tempfile.TemporaryDirectory() as folder:
            for bad in (None, {}, [], "x"):
                summary = observer.summarize(folder, [], "", START, 7, 30, bad)
                self.assertIsNone(summary["cadence"])
                self.assertNotIn("Ütemmodell", observer.render(summary))


if __name__ == "__main__":
    unittest.main()
