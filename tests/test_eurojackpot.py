import ast
import contextlib
import io
import random
import sys
import tempfile
import unittest
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from adam import eurojackpot as ej
from adam.core import ROOT, identifier

NOW = datetime(2026, 12, 3, 9, 17, tzinfo=UTC)   # 10:17 Budapest, Thursday -> target Friday 4 December
TARGET = date(2026, 12, 4)                        # a Friday, a real draw day


def draw_for(seed):
    rng = random.Random(seed)
    return sorted(rng.sample(range(1, 51), 5)), sorted(rng.sample(range(1, 13), 2))


def row(day, main, euro, year="2026"):
    cells = [year, day, *main, *euro]
    return "<tr>" + "".join(f"<td>{cell}</td>" for cell in cells) + "</tr>"


HEADER = '<table><tr><th>Év</th><th>Húzásdátum</th><th>Számok</th></tr>'


def page(*rows, header=HEADER):
    return (f"<html><body>{header}{''.join(rows)}</table></body></html>").encode("utf-8")


def history(start, count, seed=0):
    return {(start + timedelta(days=offset)).isoformat(): draw_for(seed + offset) for offset in range(count)}


def html_for(draws):
    return page(*(row(f"{date.fromisoformat(day):%Y.%m.%d}.", main, euro)
                  for day, (main, euro) in sorted(draws.items())))


def answer(main_bp, euro_bp, strategy="A legutóbb kihúzott számokat kerülöm."):
    payload = {"strategy": strategy}
    payload.update({f"m{index + 1}": main_bp[index] for index in range(ej.MAIN_COUNT)})
    payload.update({f"e{index + 1}": euro_bp[index] for index in range(ej.EURO_COUNT)})
    return payload


def with_low(base, low, total):
    """A valid basis-point distribution that rates the `low` numbers at zero (so they become the
    derived avoid-ticket), with the freed mass spread evenly over the rest to keep the exact sum."""
    bp = list(base)
    for number in low:
        bp[number - 1] = 0
    others = [index for index in range(len(bp)) if (index + 1) not in low]
    quotient, remainder = divmod(total - sum(bp), len(others))
    for rank, index in enumerate(others):
        bp[index] += quotient + (1 if rank < remainder else 0)
    return bp


def avoid_main(low):
    return with_low([ej.MAIN_FAIR_BP] * ej.MAIN_COUNT, low, ej.MAIN_SUM_BP)


def avoid_euro(low):
    return with_low(ej.reference_forecast()[1], low, ej.EURO_SUM_BP)


class FakeClient:
    provider, name, output_format = "custom", "test-model", "json_object"
    settings = {"max_output_tokens": 1000}

    def __init__(self, answers=None, error=None, received=False):
        self.answers, self.error, self.received = list(answers or []), error, received
        self.calls, self.requests = 0, []
        self.response_received, self.last_usage = False, None

    def call(self, role, data):
        self.calls += 1
        self.requests.append((role, data))
        self.response_received = self.received
        if self.error:
            raise self.error
        self.last_usage = {"total_tokens": 321}
        return self.answers.pop(0)


class EuroCase(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.ledger = ej.EuroLedger(Path(self.folder.name))
        self.prompts = {"eurojackpot": "Kerüld el a számokat."}

    def load_history(self, now=NOW):
        draws = history(date(2026, 11, 1), 30)
        ej.ingest(self.ledger, html_for(draws), {}, now)
        return draws

    def issue(self, now=NOW, client=None, ab=False, phase="all", run_id="run1", attempt="1"):
        factory = (lambda: client) if client else None
        return ej.issue(self.ledger, now, ej.active_results(self.ledger), run_id, ab, phase,
                        factory, self.prompts if client else None, attempt)

    def publish(self, when, commit="c" * 40):
        ids = [item["id"] for item in self.ledger.records("ej-forecasts")]
        return ej.record_publication(self.ledger, ids, commit, when, "run1")

    def result_day(self, day=TARGET, main=None, euro=None, now=None):
        now = now or datetime(2026, 12, 5, 0, 30, tzinfo=UTC)
        if main is None:
            main, euro = draw_for(99)
        ej.ingest(self.ledger, html_for({day.isoformat(): (main, euro)}), {}, now)
        return ej.evaluate(self.ledger, now)


class ParserTests(EuroCase):
    def test_a_valid_five_plus_two_row_is_read_in_order(self):
        parsed = ej.parse_archive(page(row("2026.12.11.", [1, 21, 22, 27, 43], [1, 2])))
        draw = parsed["draws"]["2026-12-11"]
        self.assertEqual((draw["main"], draw["euro"]), ([1, 21, 22, 27, 43], [1, 2]))
        self.assertEqual((parsed["rows"], parsed["undated"], parsed["invalid"]), (1, 0, {}))
        self.assertIn("2026.12.11.", draw["source_row"])

    def test_every_invalid_row_has_a_checked_reason_and_no_draw(self):
        rows = [
            row("2026.11.03.", [1, 1, 3, 4, 5], [1, 2]),          # duplicate main
            row("2026.11.04.", [1, 2, 3, 4, 5], [3, 3]),          # duplicate euro
            row("2026.11.05.", [1, 2, 3, 4, 51], [1, 2]),         # main out of range
            row("2026.11.06.", [1, 2, 3, 4, 5], [1, 13]),         # euro out of range
            row("2026.11.07.", [1, 2, 3, 4], [1, 2]),             # too few numbers
            row("2026.11.08.", [1, 2, 3, 4, "x"], [1, 2]),        # not an integer
            row("2026.13.40.", [1, 2, 3, 4, 5], [1, 2]),          # impossible date
        ]
        parsed = ej.parse_archive(page(*rows))
        self.assertEqual(parsed["draws"], {})
        self.assertEqual(parsed["invalid"],
                         {"duplicate": 2, "range": 2, "count": 1, "non_integer": 1, "bad_date": 1})

    def test_an_undated_row_is_counted_but_never_given_a_date(self):
        parsed = ej.parse_archive(page(row("", [1, 2, 3, 4, 5], [1, 2])))
        self.assertEqual((parsed["draws"], parsed["undated"]), ({}, 1))

    def test_conflicting_numbers_on_one_date_stay_pending(self):
        parsed = ej.parse_archive(page(row("2026.12.01.", [1, 2, 3, 4, 5], [1, 2]),
                                       row("2026.12.01.", [1, 2, 3, 4, 5], [1, 2]),
                                       row("2026.12.04.", [1, 2, 3, 4, 5], [1, 2]),
                                       row("2026.12.04.", [6, 7, 8, 9, 10], [3, 4])))
        self.assertEqual(sorted(parsed["draws"]), ["2026-12-01"])
        self.assertEqual((parsed["duplicates_same"], sorted(parsed["conflicts"])), (1, ["2026-12-04"]))

    def test_a_page_without_the_table_raises_and_the_import_records_the_error(self):
        with self.assertRaises(ej.EuroError):
            ej.parse_archive(b"<html><body><table><tr><th>Egyik</th></tr></table></body></html>")
        report = ej.ingest(self.ledger, b"<html>503</html>", {}, NOW)
        self.assertEqual((report["status"], report["error"]), ("error", "no_eurojackpot_table"))
        self.assertEqual(self.ledger.records("ej-results"), [])

    def test_the_header_row_is_skipped_and_not_scored_as_invalid(self):
        parsed = ej.parse_archive(page(row("2026.12.04.", [5, 12, 27, 35, 44], [2, 6])))
        self.assertEqual(parsed["invalid"], {})  # the "Számok" header is not mistaken for a draw

    def test_download_rejects_an_untrusted_host_or_scheme(self):
        with self.assertRaises(ej.EuroError):
            ej.fetch("https://example.com/eurojackpot.html")
        with self.assertRaises(ej.EuroError):
            ej.fetch("http://bet.szerencsejatek.hu/cmsfiles/eurojackpot.html")


class ScoringTests(EuroCase):
    def test_the_reference_is_the_fair_odds_and_scores_the_known_value(self):
        main, euro = ej.reference_forecast()
        self.assertEqual((sum(main), sum(euro)), (ej.MAIN_SUM_BP, ej.EURO_SUM_BP))
        self.assertIsNone(ej.valid_probabilities(main, euro))
        for seed in range(30):
            drawn_main, drawn_euro = draw_for(seed)
            outcome = ej.score(main, euro, drawn_main, drawn_euro)
            self.assertAlmostEqual(outcome["main_brier"], ej.MAIN_REFERENCE_BRIER)
            # the euro pool cannot be perfectly uniform in integer basis points (20000/12), so it sits
            # a few millionths off the ideal reference Brier; it must not be meaningfully different.
            self.assertAlmostEqual(outcome["euro_brier"], ej.EURO_REFERENCE_BRIER, places=4)
            self.assertAlmostEqual(outcome["main_deviation"], 0.0)

    def test_brier_and_deviation_follow_the_formulas(self):
        main = with_low([ej.MAIN_FAIR_BP] * 50, [1, 2, 3, 4, 5], ej.MAIN_SUM_BP)
        euro = ej.reference_forecast()[1]
        drawn_main, drawn_euro = [10, 20, 30, 40, 50], [1, 2]
        expected = sum((main[i] / 10000 - (i + 1 in set(drawn_main))) ** 2 for i in range(50)) / 50
        outcome = ej.score(main, euro, drawn_main, drawn_euro)
        self.assertAlmostEqual(outcome["main_brier"], expected)
        self.assertGreater(outcome["main_deviation"], 0.0)

    def test_the_avoid_ticket_is_the_least_likely_numbers_and_counts_hits(self):
        main = avoid_main([1, 2, 3, 4, 5])
        euro = avoid_euro([11, 12])
        clean = ej.score(main, euro, [10, 20, 30, 40, 50], [1, 2])
        self.assertEqual((clean["avoid_main"], clean["avoid_euro"]), ([1, 2, 3, 4, 5], [11, 12]))
        self.assertEqual((clean["avoid_hits"], clean["avoided_all"]), (0, True))
        caught = ej.score(main, euro, [1, 2, 30, 40, 50], [11, 12])
        self.assertEqual((caught["avoid_hits"], caught["avoided_all"]), (4, False))

    def test_bad_sum_length_type_or_range_get_no_score(self):
        good_main, good_euro = ej.reference_forecast()
        cases = {
            "sum": ([ej.MAIN_FAIR_BP] * 49 + [ej.MAIN_FAIR_BP + 1], good_euro),
            "length": ([ej.MAIN_FAIR_BP] * 49, good_euro),
            "range": ([10001] + [0] * 48 + [ej.MAIN_SUM_BP - 10001], good_euro),
            "type": ([float(ej.MAIN_FAIR_BP)] * 50, good_euro),
        }
        for reason, (main, euro) in cases.items():
            with self.subTest(reason=reason):
                self.assertEqual(ej.valid_probabilities(main, euro), reason)
                with self.assertRaises(ej.EuroError):
                    ej.score(main, euro, [1, 2, 3, 4, 5], [1, 2])
        self.assertEqual(ej.valid_probabilities(good_main, good_euro[:-1] + [good_euro[-1] + 1]), "sum")

    def test_the_chance_constants_match_the_combinatorics(self):
        self.assertAlmostEqual(ej.EXPECTED_HITS, 5 * 5 / 50 + 2 * 2 / 12)
        self.assertAlmostEqual(ej.CHANCE_AVOID_ALL, 0.3932, places=3)

    def test_probability_lists_ignore_the_strategy_field_and_need_every_number(self):
        main, euro = ej.reference_forecast()
        extracted_main, extracted_euro = ej.probability_lists(answer(main, euro))
        self.assertEqual((extracted_main, extracted_euro), (main, euro))
        short = answer(main, euro)
        del short["m50"]
        self.assertEqual(ej.probability_lists(short), (None, None))


class TimingTests(EuroCase):
    def test_a_forecast_is_issued_only_for_a_draw_day(self):
        tuesday = self.issue(datetime(2026, 11, 30, 9, 17, tzinfo=UTC))  # local Monday -> target Tuesday 1 Dec
        self.assertEqual((tuesday["target"], tuesday["skipped"]), ("2026-12-01", None))
        wednesday = ej.issue(self.ledger, datetime(2026, 12, 1, 9, 17, tzinfo=UTC), {}, "run")  # target Wednesday
        self.assertEqual((wednesday["target"], wednesday["skipped"]), ("2026-12-02", "not_a_draw_day"))

    def test_deadline_is_the_start_of_the_target_day_in_budapest(self):
        self.assertEqual(ej.deadline_utc(date(2026, 12, 4)), datetime(2026, 12, 3, 23, 0, tzinfo=UTC))
        self.assertEqual(ej.deadline_utc(date(2026, 7, 3)), datetime(2026, 7, 2, 22, 0, tzinfo=UTC))

    def test_a_late_run_cannot_backdate_and_a_known_result_is_missed(self):
        late = datetime(2026, 12, 3, 23, 30, tzinfo=UTC)  # already 00:30 on 4 December in Budapest
        self.assertEqual(ej.issue(self.ledger, late, {}, "run")["target"], "2026-12-05")  # never the passed 4 Dec
        self.assertFalse(self.ledger.get("ej-forecasts", ej.forecast_key(TARGET, "reference")))
        known = {"2026-12-04": {"main": [1, 2, 3, 4, 5], "euro": [1, 2]}}
        self.assertEqual(ej.issue(self.ledger, NOW, known, "run")["skipped"], "missed_result_already_known")

    def test_repeated_runs_publish_one_reference_forecast(self):
        self.assertEqual(self.issue()["created"], ["ej-2026-12-04-reference"])
        self.assertEqual(self.issue(NOW + timedelta(minutes=5))["created"], [])
        self.assertEqual(len(self.ledger.records("ej-forecasts")), 1)


class LifecycleTests(EuroCase):
    def test_the_same_archive_twice_gives_the_same_state(self):
        draws = history(date(2026, 11, 1), 30)
        ej.ingest(self.ledger, html_for(draws), {}, NOW)
        before = sorted((r["id"], r["main"], r["euro"]) for r in self.ledger.records("ej-results"))
        second = ej.ingest(self.ledger, html_for(draws), {}, NOW + timedelta(hours=14))
        self.assertEqual(sorted((r["id"], r["main"], r["euro"]) for r in self.ledger.records("ej-results")), before)
        self.assertEqual((second["new_results"], second["revisions"]), ([], []))

    def test_the_reference_is_scored_against_the_result(self):
        self.load_history()
        self.issue()
        self.publish(NOW + timedelta(minutes=3))
        self.result_day(TARGET, [10, 20, 30, 40, 50], [5, 6])
        (evaluation,) = self.ledger.records("ej-evaluations")
        self.assertEqual(evaluation["variant"], "reference")
        self.assertAlmostEqual(evaluation["main_brier"], ej.MAIN_REFERENCE_BRIER)
        self.assertEqual(evaluation["live"], True)

    def test_a_corrected_row_adds_one_active_evaluation_and_keeps_history(self):
        self.load_history()
        self.issue()
        self.publish(NOW + timedelta(minutes=3))
        self.result_day(TARGET, [1, 2, 3, 4, 5], [1, 2])
        self.result_day(TARGET, [6, 7, 8, 9, 10], [3, 4], now=datetime(2026, 12, 7, 9, 0, tzinfo=UTC))
        results = [r for r in self.ledger.records("ej-results") if r["date"] == "2026-12-04"]
        self.assertEqual(sorted(bool(r["supersedes"]) for r in results), [False, True])
        evaluations = self.ledger.records("ej-evaluations")
        replaced = {item["supersedes"] for item in evaluations}
        active = [item for item in evaluations if item["id"] not in replaced]
        self.assertEqual((len(evaluations), len(active)), (2, 1))
        self.assertEqual(active[0]["result_id"], ej.active_results(self.ledger)["2026-12-04"]["id"])

    def test_confirmation_needs_the_commit_on_the_remote(self):
        self.issue()
        forecast_id = self.ledger.records("ej-forecasts")[0]["id"]
        state = Path(self.folder.name)
        with self.assertRaises(ej.EuroError):
            ej.confirm(self.ledger, state, "a" * 40, NOW, "run", verify=lambda *_: False,
                       listing=lambda *_: [forecast_id])
        key = ej.confirm(self.ledger, state, "a" * 40, NOW + timedelta(minutes=2), "run",
                         verify=lambda *_: True, listing=lambda *_: [forecast_id])
        self.assertTrue(key)
        self.assertIsNone(ej.confirm(self.ledger, state, "b" * 40, NOW + timedelta(hours=1), "run",
                                     verify=lambda *_: True, listing=lambda *_: [forecast_id]))


class VariantTests(EuroCase):
    def run_ab(self, client, now=NOW):
        self.load_history()
        return self.issue(now, client=client, ab=True)

    def test_a_and_b_share_the_frozen_input_except_the_memory_and_store_the_strategy(self):
        client = FakeClient([answer(*ej.reference_forecast(), strategy="A"),
                             answer(avoid_main([7, 8, 9, 10, 11]), avoid_euro([1, 2]), strategy="B terv")])
        summary = self.run_ab(client)
        self.assertEqual(client.calls, 2)
        self.assertEqual(client.requests[0][0], "eurojackpot")  # the role the schema is keyed on
        request_a = self.ledger.get("ej-requests", "ej-2026-12-04-a")
        request_b = self.ledger.get("ej-requests", "ej-2026-12-04-b")
        self.assertEqual({k: v for k, v in request_b["request"].items() if k != "feedback_memory"}, request_a["request"])
        self.assertIn("Még nincs lezárt saját eset", request_b["request"]["feedback_memory"])
        self.assertNotIn("feedback_memory", request_a["request"])
        forecasts = {item["variant"]: item for item in self.ledger.records("ej-forecasts")}
        self.assertEqual(set(forecasts), {"reference", "a", "b"})
        self.assertEqual(forecasts["b"]["strategy"], "B terv")
        self.assertEqual(forecasts["b"]["avoid_main"], [7, 8, 9, 10, 11])
        self.assertEqual(forecasts["a"]["series"], ej.series_id("a", forecasts["a"]["model"]))

    def test_an_invalid_model_answer_is_recorded_and_not_replaced_by_the_reference(self):
        bad = answer(*ej.reference_forecast())
        bad["m1"] += 1  # breaks the main-pool sum
        client = FakeClient([bad, answer(*ej.reference_forecast())])
        self.run_ab(client)
        forecasts = {item["variant"]: item for item in self.ledger.records("ej-forecasts")}
        self.assertEqual((forecasts["a"]["status"], forecasts["a"]["reason"]), ("invalid", "sum"))
        self.assertIsNone(forecasts["a"]["main_bp"])

    def test_an_api_outage_leaves_a_gap_and_the_reference_still_closes(self):
        client = FakeClient(error=RuntimeError("timeout"))
        self.run_ab(client)
        forecasts = {item["variant"]: item for item in self.ledger.records("ej-forecasts")}
        self.assertEqual((forecasts["a"]["status"], forecasts["b"]["status"]), ("missing", "missing"))
        self.publish(NOW + timedelta(minutes=3))
        self.result_day()
        self.assertEqual([item["variant"] for item in self.ledger.records("ej-evaluations")], ["reference"])

    def test_the_memory_tells_the_model_that_no_strategy_beats_chance(self):
        self.load_history()
        client = FakeClient([answer(*ej.reference_forecast()),
                             answer(avoid_main([1, 2, 3, 4, 5]), avoid_euro([1, 2]))])
        self.issue(NOW, client=client, ab=True)
        self.publish(NOW + timedelta(minutes=3))
        self.result_day(TARGET, [6, 7, 8, 9, 10], [3, 4], now=NOW + timedelta(days=1, hours=1))
        memory = ej.build_memory(self.ledger, NOW + timedelta(days=2))
        self.assertEqual(memory["cases"], 1)
        self.assertIn("semmilyen elkerülési stratégia nem veri a véletlent", memory["text"])
        self.assertEqual(memory["recent_avoid_hits"], [memory["mean_avoid_hits"]])


class ReplayAndReportTests(EuroCase):
    def test_replay_sees_only_earlier_rows_and_matches_the_reference_theory(self):
        draws = history(date(2026, 1, 1), 50)
        seen = []

        def spy(past, day):
            seen.append(len(past))
            self.assertTrue(all(earlier < day for earlier in past))
            return ej.reference_forecast()

        result = ej.replay(draws, spy)
        self.assertEqual(seen, list(range(50)))
        self.assertEqual(result["label"], "történeti")
        self.assertAlmostEqual(result["mean_main_brier"], ej.MAIN_REFERENCE_BRIER)

    def test_the_report_states_the_control_and_the_luck_baseline(self):
        self.load_history()
        self.issue()
        self.publish(NOW + timedelta(minutes=3))
        self.result_day(TARGET, [1, 2, 3, 4, 5], [1, 2])
        text = ej.report(self.ledger, datetime(2026, 12, 5, 9, 0, tzinfo=UTC))
        self.assertIn("kísértés", text)
        self.assertIn("Nincs fogadás, nincs ajánlás.", text)
        self.assertIn("39%", text)  # the chance all-avoided rate is shown so luck is explicit
        self.assertIn("| reference | `reference` | 1 |", text)


class CommandAndIsolationTests(EuroCase):
    def test_a_full_local_cycle_through_the_command_line(self):
        archive = Path(self.folder.name) / "archive.html"
        state = Path(self.folder.name) / "state"
        archive.write_bytes(html_for(history(date(2026, 11, 1), 30)))

        def run(*args):
            with contextlib.redirect_stdout(io.StringIO()):
                with patch.object(sys, "argv", ["eurojackpot", *args]):
                    return ej.main()

        self.assertEqual(run("run", "--state", str(state), "--html", str(archive), "--mode", "issue",
                             "--now", "2026-12-03T09:17:00+00:00"), 0)
        ledger = ej.EuroLedger(state)
        forecast_ids = [item["id"] for item in ledger.records("ej-forecasts")]
        self.assertEqual(forecast_ids, ["ej-2026-12-04-reference"])
        ej.record_publication(ledger, forecast_ids, "d" * 40, datetime(2026, 12, 3, 9, 20, tzinfo=UTC), "local")
        archive.write_bytes(html_for({**history(date(2026, 11, 1), 30), "2026-12-04": ([3, 9, 18, 27, 44], [2, 7])}))
        self.assertEqual(run("run", "--state", str(state), "--html", str(archive), "--mode", "check",
                             "--now", "2026-12-05T00:30:00+00:00"), 0)
        self.assertEqual(run("report", "--state", str(state), "--now", "2026-12-05T00:31:00+00:00"), 0)
        (evaluation,) = ledger.records("ej-evaluations")
        self.assertEqual(evaluation["live"], True)
        self.assertIn("| reference | `reference` | 1 |", (state / "README.md").read_text(encoding="utf-8"))

    def test_the_replay_command_writes_only_a_report_and_no_records(self):
        archive = Path(self.folder.name) / "archive.html"
        archive.write_bytes(html_for(history(date(2026, 1, 1), 20)))
        with tempfile.TemporaryDirectory() as folder, contextlib.redirect_stdout(io.StringIO()) as out:
            with patch.object(sys, "argv", ["eurojackpot", "replay", "--html", str(archive), "--state", folder]):
                self.assertEqual(ej.main(), 0)
            self.assertTrue((Path(folder) / "historical-replay.md").exists())
            self.assertFalse((Path(folder) / "records").exists())
        self.assertIn("Mind kikerülve:", out.getvalue())

    def test_the_lab_is_isolated_from_the_pipeline_and_the_other_labs(self):
        source = (ROOT / "adam" / "eurojackpot.py").read_text(encoding="utf-8")
        local = {node.module for node in ast.walk(ast.parse(source))
                 if isinstance(node, ast.ImportFrom) and node.level}
        self.assertTrue(local <= {"core", "model"}, local)
        for path in (ROOT / "adam").glob("*.py"):
            if path.name == "eurojackpot.py":
                continue
            imports = {node.module or "" for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
                       if isinstance(node, ast.ImportFrom)}
            self.assertNotIn("eurojackpot", imports, path.name)


if __name__ == "__main__":
    unittest.main()
