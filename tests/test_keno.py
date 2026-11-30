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

from adam import keno
from adam.core import ROOT, identifier

SAMPLE = ROOT / "tests" / "data" / "keno_sample.html"
VERIFIED = [1, 8, 10, 11, 16, 17, 19, 21, 22, 26, 38, 42, 45, 48, 57, 60, 63, 67, 74, 76]
HEADER = ('<table><tr><th>Év</th><th>Hét</th><th>Nap</th><th>Húzásdátum</th><th colspan="20">Számok</th></tr>')
NOW = datetime(2026, 12, 1, 9, 17, tzinfo=UTC)  # 10:17 in Budapest
TARGET = date(2026, 12, 2)


def numbers_for(seed):
    return sorted(random.Random(seed).sample(range(1, 81), 20))


def row(day, numbers, year="2026"):
    cells = [year, "1", "1", day, *numbers]
    return "<tr>" + "".join(f"<td>{cell}</td>" for cell in cells) + "</tr>"


def page(*rows, header=HEADER):
    return (f"<html><body>{header}{''.join(rows)}</table></body></html>").encode("utf-8")


def history(start, count, seed=0):
    days = [start + timedelta(days=offset) for offset in range(count)]
    return {day.isoformat(): numbers_for(seed + index) for index, day in enumerate(days)}


def html_for(draws):
    return page(*(row(f"{date.fromisoformat(day):%Y.%m.%d}.", numbers) for day, numbers in sorted(draws.items())))


class FakeClient:
    provider, name, output_format = "custom", "test-model", "json_object"
    settings = {"max_output_tokens": 1000}

    def __init__(self, answers=None, error=None, received=False):
        self.answers, self.error, self.received = list(answers or []), error, received
        self.calls, self.requests = 0, []
        self.response_received, self.last_usage = False, None

    def call(self, role, data):
        self.calls += 1
        self.requests.append(data)
        self.response_received = self.received
        if self.error:
            raise self.error
        self.last_usage = {"total_tokens": 321}
        return {"probabilities_bp": self.answers.pop(0)}


def tilted(offset=100):
    values = [2500 + offset] * 40 + [2500 - offset] * 40
    assert sum(values) == keno.TOTAL_BP
    return values


class KenoCase(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.ledger = keno.KenoLedger(Path(self.folder.name))
        self.prompts = {"keno": "Becsülj."}

    def load_history(self, now=NOW):
        draws = history(date(2026, 11, 1), 30)
        keno.ingest(self.ledger, html_for(draws), {}, now)
        return draws

    def issue(self, now=NOW, client=None, ab=False, phase="all", run_id="run1", attempt="1"):
        factory = (lambda: client) if client else None
        return keno.issue(self.ledger, now, keno.active_results(self.ledger), run_id, ab, phase,
                          factory, self.prompts if client else None, attempt)

    def publish(self, when, commit="c" * 40):
        ids = [item["id"] for item in self.ledger.records("keno-forecasts")]
        return keno.record_publication(self.ledger, ids, commit, when, "run1")

    def result_day(self, day=TARGET, numbers=None, now=None):
        now = now or datetime(2026, 12, 3, 0, 30, tzinfo=UTC)
        keno.ingest(self.ledger, html_for({day.isoformat(): numbers or numbers_for(99)}), {}, now)
        return keno.evaluate(self.ledger, now)


class ParserTests(KenoCase):
    def test_the_verified_sample_row_dated_and_undated_rows(self):
        parsed = keno.parse_archive(SAMPLE.read_bytes())
        self.assertEqual(sorted(parsed["draws"]), ["2026-11-27", "2026-11-28"])
        self.assertEqual(parsed["draws"]["2026-11-28"]["numbers"], VERIFIED)
        self.assertEqual((parsed["rows"], parsed["undated"], parsed["invalid"]), (3, 1, {}))
        self.assertEqual(parsed["draws"]["2026-11-28"]["row_sha256"],
                         keno.row_sha("2026-11-28", VERIFIED))
        self.assertIn("2026.11.28.", parsed["draws"]["2026-11-28"]["source_row"])

    def test_every_invalid_row_has_a_checked_reason_and_no_draw(self):
        good = numbers_for(1)
        rows = [
            row("2026.11.01.", [*good[:19], good[0]]),          # duplicate number
            row("2026.11.02.", good[:19]),                      # 19 numbers
            row("2026.11.03.", [*good, 81 if 81 not in good else 79]),  # 21 numbers
            row("2026.11.04.", [0, *good[1:]]),                 # zero
            row("2026.11.05.", [81, *good[1:]]),                # 81
            row("2026.11.06.", [*good[:10], "", *good[11:]]),   # empty cell
            row("2026.11.07.", [*good[:10], "x", *good[11:]]),  # not an integer
            row("2026.13.40.", good),                           # impossible date
        ]
        parsed = keno.parse_archive(page(*rows))
        self.assertEqual(parsed["draws"], {})
        self.assertEqual(parsed["invalid"], {"duplicate": 1, "count": 2, "range": 2, "empty_cell": 1,
                                             "non_integer": 1, "bad_date": 1})

    def test_repeated_date_is_one_record_but_conflicting_numbers_stay_pending(self):
        first, second = numbers_for(1), numbers_for(2)
        parsed = keno.parse_archive(page(row("2026.11.01.", first), row("2026.11.01.", first),
                                         row("2026.11.02.", first), row("2026.11.02.", second)))
        self.assertEqual(sorted(parsed["draws"]), ["2026-11-01"])
        self.assertEqual((parsed["duplicates_same"], sorted(parsed["conflicts"])), (1, ["2026-11-02"]))
        report = keno.ingest(self.ledger, page(row("2026.11.30.", first), row("2026.11.30.", second)), {}, NOW)
        self.assertEqual((report["new_results"], report["conflict_dates"]), ([], ["2026-11-30"]))

    def test_a_page_without_the_table_creates_an_error_report_and_no_results(self):
        with self.assertRaises(keno.KenoError):
            keno.parse_archive(b"<html><body><h1>Hiba</h1><table><tr><th>Egyik</th></tr></table></body></html>")
        report = keno.ingest(self.ledger, b"<html>503 Service Unavailable</html>", {}, NOW)
        self.assertEqual((report["status"], report["error"]), ("error", "no_keno_table"))
        self.assertEqual(self.ledger.records("keno-results"), [])
        self.assertEqual(len(self.ledger.records("keno-imports")), 1)

    def test_encoding_spacing_and_a_shifted_column_layout(self):
        legacy = ('<table><tr><th>Év</th><th>Húzásdátum</th><th>Nyeremény</th><th colspan="20">Számok</th></tr>'
                  f'<tr><td>2026</td><td>2026. 11. 28. </td><td>&nbsp;</td>'
                  + "".join(f"<td>&nbsp;{n}</td>" for n in VERIFIED) + "</tr></table>").encode("cp1250")
        parsed = keno.parse_archive(legacy)
        self.assertEqual(parsed["draws"]["2026-11-28"]["numbers"], VERIFIED)

    def test_download_limits_and_untrusted_hosts(self):
        with self.assertRaises(keno.KenoError):
            keno.fetch("https://example.com/keno.html")
        with self.assertRaises(keno.KenoError):
            keno.fetch("http://bet.szerencsejatek.hu/cmsfiles/keno.html")


class ScoringTests(KenoCase):
    def test_the_reference_scores_exactly_the_known_value_on_any_valid_draw(self):
        for seed in range(40):
            outcome = keno.score([2500] * 80, numbers_for(seed))
            self.assertEqual((outcome["brier"], outcome["excess_brier"], outcome["deviation"]), (0.1875, 0.0, 0.0))

    def test_deviation_and_brier_follow_the_formulas(self):
        values, drawn = tilted(), numbers_for(5)
        expected = sum((values[i] / 10000 - (i + 1 in drawn)) ** 2 for i in range(80)) / 80
        outcome = keno.score(values, drawn)
        self.assertAlmostEqual(outcome["brier"], expected)
        self.assertAlmostEqual(outcome["deviation"], 0.01 ** 2)

    def test_bad_sum_length_or_type_get_no_model_score(self):
        cases = {"sum": [2500] * 79 + [2501], "length": [2500] * 79, "range": [10001] + [2500] * 79,
                 "type": [2500.0] * 80}
        for reason, values in cases.items():
            with self.subTest(reason=reason):
                self.assertEqual(keno.valid_probabilities(values), reason)
                with self.assertRaises(keno.KenoError):
                    keno.score(values, numbers_for(1))
        self.assertEqual(keno.valid_probabilities([True] + [2500] * 79), "type")
        self.assertIsNone(keno.valid_probabilities(tilted()))

    def test_top_ten_is_fixed_with_a_stable_tie_order(self):
        self.assertEqual(keno.top_numbers([2500] * 80), list(range(1, 11)))
        values = [2500] * 80
        values[79], values[0], values[40] = 2600, 2600, 2400
        values[10] = 2400
        self.assertEqual(keno.top_numbers(values)[:2], [1, 80])


class TimingTests(KenoCase):
    def test_deadline_is_the_start_of_the_target_day_in_budapest_across_dst(self):
        self.assertEqual(keno.deadline_utc(date(2026, 12, 2)), datetime(2026, 12, 1, 23, 0, tzinfo=UTC))
        self.assertEqual(keno.deadline_utc(date(2026, 7, 2)), datetime(2026, 7, 1, 22, 0, tzinfo=UTC))
        self.assertEqual(keno.deadline_utc(date(2026, 3, 30)), datetime(2026, 3, 29, 22, 0, tzinfo=UTC))
        self.assertEqual(keno.deadline_utc(date(2026, 3, 29)), datetime(2026, 3, 28, 23, 0, tzinfo=UTC))
        self.assertEqual(keno.deadline_utc(date(2026, 10, 26)), datetime(2026, 10, 25, 23, 0, tzinfo=UTC))
        self.assertEqual(keno.deadline_utc(date(2026, 10, 25)), datetime(2026, 10, 24, 22, 0, tzinfo=UTC))

    def test_a_forecast_is_only_issued_for_the_local_tomorrow_across_midnight_and_new_year(self):
        cases = ((datetime(2026, 12, 31, 22, 30, tzinfo=UTC), date(2027, 1, 1)),
                 (datetime(2026, 12, 31, 23, 30, tzinfo=UTC), date(2027, 1, 2)),  # already 00:30 local
                 (datetime(2026, 3, 28, 23, 30, tzinfo=UTC), date(2026, 3, 30)),  # spring DST night
                 (datetime(2026, 10, 24, 22, 30, tzinfo=UTC), date(2026, 10, 26)))  # autumn DST night
        for now, target in cases:
            with self.subTest(now=now):
                summary = keno.issue(self.ledger, now, {}, "run")
                self.assertEqual(summary["target"], target.isoformat())
        targets = {item["target_date"] for item in self.ledger.records("keno-forecasts")}
        self.assertNotIn("2027-01-01", {item["target_date"] for item in self.ledger.records("keno-forecasts")
                                        if item["generated_at"].startswith("2026-12-31T23")})
        self.assertEqual(len(targets), 4)

    def test_a_late_workflow_cannot_backdate_and_a_known_result_is_missed(self):
        late = datetime(2026, 12, 1, 23, 30, tzinfo=UTC)  # 00:30 on 2 December in Budapest
        summary = keno.issue(self.ledger, late, {}, "run")
        self.assertEqual(summary["target"], "2026-12-03")
        self.assertFalse(self.ledger.get("keno-forecasts", keno.forecast_key(TARGET, "reference")))
        known = {"2026-12-02": {"numbers": numbers_for(1)}}
        self.assertEqual(keno.issue(self.ledger, NOW, known, "run")["skipped"], "missed_result_already_known")

    def test_restart_manual_run_and_parallel_start_publish_one_official_forecast(self):
        self.assertEqual(self.issue()["created"], ["keno-2026-12-02-reference"])
        self.assertEqual(self.issue(NOW + timedelta(minutes=5))["created"], [])
        self.assertEqual(self.issue(NOW + timedelta(hours=2), run_id="run2")["created"], [])
        self.assertEqual(len(self.ledger.records("keno-forecasts")), 1)

    def test_only_a_verifiably_early_push_counts_as_live(self):
        self.issue()
        forecast = self.ledger.records("keno-forecasts")[0]
        early = {"pushed_at": "2026-12-01T22:59:59+00:00"}
        self.assertEqual(keno.live_status(forecast, early), (True, "ok"))
        for pushed in ("2026-12-01T23:00:00+00:00", "2026-12-02T08:00:00+00:00"):
            self.assertEqual(keno.live_status(forecast, {"pushed_at": pushed}), (False, "late"))
        self.assertEqual(keno.live_status(forecast, None), (False, "unverified"))
        late_forecast = {**forecast, "generated_at": "2026-12-01T23:30:00+00:00"}
        self.assertEqual(keno.live_status(late_forecast, early), (False, "late"))


class LifecycleTests(KenoCase):
    def test_the_same_archive_twice_gives_the_same_business_state(self):
        draws = history(date(2026, 11, 1), 30)
        keno.ingest(self.ledger, html_for(draws), {}, NOW)
        before = sorted((r["id"], r["numbers"]) for r in self.ledger.records("keno-results"))
        second = keno.ingest(self.ledger, html_for(draws), {}, NOW + timedelta(hours=14))
        self.assertEqual(sorted((r["id"], r["numbers"]) for r in self.ledger.records("keno-results")), before)
        self.assertEqual((second["new_results"], second["revisions"]), ([], []))
        self.assertEqual(len(self.ledger.records("keno-imports")), 2)

    def test_another_days_row_never_rescores_an_old_draw(self):
        self.load_history()
        self.issue()
        self.publish(NOW + timedelta(minutes=3))
        self.result_day()
        first = self.ledger.records("keno-evaluations")
        self.result_day(TARGET + timedelta(days=1), now=datetime(2026, 12, 4, 0, 30, tzinfo=UTC))
        self.assertEqual(self.ledger.records("keno-evaluations"), first)

    def test_a_corrected_row_adds_one_active_evaluation_and_keeps_the_history(self):
        self.load_history()
        self.issue()
        self.publish(NOW + timedelta(minutes=3))
        forecast_before = self.ledger.get("keno-forecasts", keno.forecast_key(TARGET, "reference"))
        self.result_day(numbers=numbers_for(7))
        self.result_day(numbers=numbers_for(8), now=datetime(2026, 12, 6, 9, 0, tzinfo=UTC))
        results = [r for r in self.ledger.records("keno-results") if r["date"] == "2026-12-02"]
        self.assertEqual(sorted(bool(r["supersedes"]) for r in results), [False, True])
        evaluations = self.ledger.records("keno-evaluations")
        self.assertEqual(len(evaluations), 2)
        replaced = {item["supersedes"] for item in evaluations}
        active = [item for item in evaluations if item["id"] not in replaced]
        self.assertEqual(len(active), 1)
        self.assertEqual(active[0]["result_id"], keno.active_results(self.ledger)["2026-12-02"]["id"])
        self.assertEqual(active[0]["brier"], 0.1875)
        self.assertEqual(self.ledger.get("keno-forecasts", keno.forecast_key(TARGET, "reference")), forecast_before)
        revised = keno.ingest(self.ledger, html_for({"2026-12-02": numbers_for(8)}), {},
                              datetime(2026, 12, 7, tzinfo=UTC))
        self.assertEqual(revised["revisions"], [])

    def test_late_result_with_unverified_publication_is_not_live_and_stays_so(self):
        self.load_history()
        self.issue()
        self.result_day(now=datetime(2026, 12, 9, 7, 0, tzinfo=UTC))
        (evaluation,) = self.ledger.records("keno-evaluations")
        self.assertEqual((evaluation["live"], evaluation["live_reason"]), (False, "unverified"))
        self.publish(datetime(2026, 12, 9, 8, 0, tzinfo=UTC))
        keno.evaluate(self.ledger, datetime(2026, 12, 9, 9, 0, tzinfo=UTC))
        self.assertEqual(self.ledger.records("keno-evaluations"), [evaluation])

    def test_confirmation_needs_the_commit_on_the_remote_and_records_each_forecast_once(self):
        self.issue()
        ledger_id = self.ledger.records("keno-forecasts")[0]["id"]
        state = Path(self.folder.name)
        with self.assertRaises(keno.KenoError):
            keno.confirm(self.ledger, state, "a" * 40, NOW, "run", verify=lambda *_: False, listing=lambda *_: [ledger_id])
        key = keno.confirm(self.ledger, state, "a" * 40, NOW + timedelta(minutes=2), "run",
                           verify=lambda *_: True, listing=lambda *_: [ledger_id])
        self.assertTrue(key)
        self.assertIsNone(keno.confirm(self.ledger, state, "b" * 40, NOW + timedelta(hours=1), "run",
                                       verify=lambda *_: True, listing=lambda *_: [ledger_id]))

    def test_the_report_counts_missed_days_and_flags_old_pending_days(self):
        self.load_history()
        self.issue()
        self.publish(NOW + timedelta(minutes=3))
        keno.ingest(self.ledger, html_for({"2026-12-03": numbers_for(3), "2026-12-04": numbers_for(4)}), {},
                    datetime(2026, 12, 5, 9, 0, tzinfo=UTC))
        text = keno.report(self.ledger, datetime(2026, 12, 6, 9, 0, tzinfo=UTC))
        self.assertIn("Kihagyott nap (nincs időben kiadott becslés): 2", text)
        self.assertIn("Két napnál régebbi, még lezáratlan nap (pótolható): 2026-12-02", text)
        self.assertIn("Nincs fogadás, nincs ajánlás.", text)
        self.assertIn("Forráskésés", text)  # only live days (from the first forecast on) are timed

    def test_the_backfilled_first_import_does_not_pretend_to_measure_source_delay(self):
        self.load_history()
        text = keno.report(self.ledger, NOW)
        self.assertNotIn("Forráskésés", text)


class VariantTests(KenoCase):
    def run_ab(self, client, now=NOW):
        self.load_history()
        return self.issue(now, client=client, ab=True)

    def test_a_and_b_get_the_same_frozen_input_except_the_memory(self):
        client = FakeClient([[2500] * 80, tilted()])
        summary = self.run_ab(client)
        self.assertEqual(client.calls, 2)
        self.assertIn("reserved:a", summary["created"])
        request_a = self.ledger.get("keno-requests", "keno-2026-12-02-a")
        request_b = self.ledger.get("keno-requests", "keno-2026-12-02-b")
        self.assertEqual({k: v for k, v in request_b["request"].items() if k != "feedback_memory"}, request_a["request"])
        self.assertIn("Még nincs lezárt saját eset", request_b["request"]["feedback_memory"])
        self.assertEqual(request_a["input_sha256"], request_b["input_sha256"])
        self.assertNotIn("feedback_memory", request_a["request"])
        self.assertEqual(request_a["request"]["draws_counted"], 30)
        forecasts = {item["variant"]: item for item in self.ledger.records("keno-forecasts")}
        self.assertEqual(set(forecasts), {"reference", "a", "b"})
        self.assertEqual(forecasts["b"]["probabilities_bp"], tilted())
        self.assertEqual(forecasts["a"]["usage"], {"total_tokens": 321})
        self.assertNotEqual(forecasts["a"]["series"], "reference")
        self.assertEqual(forecasts["a"]["series"], keno.series_id("a", forecasts["a"]["model"]))
        self.assertEqual(forecasts["b"]["memory"]["cases"], 0)

    def test_an_invalid_model_answer_is_recorded_as_invalid_and_never_replaced_by_the_reference(self):
        client = FakeClient([[2500] * 79 + [2501], tilted()])
        self.run_ab(client)
        forecasts = {item["variant"]: item for item in self.ledger.records("keno-forecasts")}
        self.assertEqual((forecasts["a"]["status"], forecasts["a"]["reason"]), ("invalid", "sum"))
        self.assertIsNone(forecasts["a"]["probabilities_bp"])
        self.assertEqual(forecasts["a"]["raw_response"]["probabilities_bp"][-1], 2501)
        self.publish(NOW + timedelta(minutes=3))
        self.result_day()
        self.assertEqual({item["variant"] for item in self.ledger.records("keno-evaluations")}, {"reference", "b"})

    def test_an_api_outage_leaves_a_gap_and_the_reference_still_closes(self):
        error = RuntimeError("timeout")
        client = FakeClient(error=error)
        self.run_ab(client)
        forecasts = {item["variant"]: item for item in self.ledger.records("keno-forecasts")}
        self.assertEqual((forecasts["a"]["status"], forecasts["b"]["status"]), ("missing", "missing"))
        self.publish(NOW + timedelta(minutes=3))
        self.result_day()
        self.assertEqual([item["variant"] for item in self.ledger.records("keno-evaluations")], ["reference"])
        text = keno.report(self.ledger, datetime(2026, 12, 3, 9, 0, tzinfo=UTC))
        self.assertIn("hiányzó modellválasz: 2", text)
        self.assertIn("Még nincs közös, élő A–B nap.", text)

    def test_a_crash_between_reservation_and_call_is_recorded_not_resent(self):
        self.load_history()
        client = FakeClient([[2500] * 80, tilted()])
        self.issue(client=client, ab=True, phase="reserve")
        self.assertEqual(client.calls, 0)
        self.assertEqual(len(self.ledger.records("keno-requests")), 2)
        self.issue(NOW + timedelta(hours=1), client=client, ab=True, phase="call", run_id="run1", attempt="2")
        self.assertEqual(client.calls, 0)
        forecasts = {item["variant"]: item for item in self.ledger.records("keno-forecasts")}
        self.assertEqual((forecasts["a"]["status"], forecasts["a"]["reason"]), ("missing", "uncertain_outcome"))
        self.issue(NOW + timedelta(hours=2), client=client, ab=True, phase="all", run_id="run3")
        self.assertEqual(client.calls, 0)

    def test_the_call_phase_of_the_same_attempt_calls_each_variant_exactly_once(self):
        self.load_history()
        client = FakeClient([[2500] * 80, tilted(50)])
        self.issue(client=client, ab=True, phase="reserve")
        self.issue(NOW + timedelta(minutes=2), client=client, ab=True, phase="call")
        self.issue(NOW + timedelta(minutes=3), client=client, ab=True, phase="call")
        self.assertEqual(client.calls, 2)

    def test_a_late_call_after_the_deadline_is_a_gap(self):
        self.load_history()
        client = FakeClient([[2500] * 80, tilted()])
        self.issue(client=client, ab=True, phase="reserve")
        late = datetime(2026, 12, 1, 23, 5, tzinfo=UTC)
        self.issue(late, client=client, ab=True, phase="call")
        self.assertEqual(client.calls, 0)
        self.assertEqual(self.ledger.get("keno-forecasts", "keno-2026-12-02-a")["reason"], "after_deadline")

    def test_a_later_row_or_correction_cannot_change_a_recorded_input_or_memory(self):
        client = FakeClient([[2500] * 80, tilted()])
        self.run_ab(client)
        request = self.ledger.get("keno-requests", "keno-2026-12-02-a")
        closed = datetime.fromisoformat(request["reserved_at"])
        keno.ingest(self.ledger, html_for({"2026-12-02": numbers_for(50), "2026-11-15": numbers_for(60)}), {},
                    datetime(2026, 12, 8, tzinfo=UTC))
        rebuilt = keno.reconstruct_input(self.ledger, TARGET, closed)
        self.assertEqual(keno.sha(rebuilt), request["input_sha256"])
        self.assertEqual(rebuilt, {k: v for k, v in request["request"].items() if k != "feedback_memory"})
        self.assertEqual(keno.sha(request["request"]), request["request_sha256"])

    def test_the_memory_summarizes_only_closed_live_b_cases_and_is_kept_with_the_forecast(self):
        self.load_history()
        for index, offset in enumerate((100, 200)):
            day = date(2026, 12, 2) + timedelta(days=index)
            now = datetime(2026, 12, 1, 9, 17, tzinfo=UTC) + timedelta(days=index)
            client = FakeClient([[2500] * 80, tilted(offset)])
            self.issue(now, client=client, ab=True)
            self.publish(now + timedelta(minutes=3), commit=f"{index}" * 40)
            self.result_day(day, numbers_for(70 + index), now=now + timedelta(days=1, hours=1))
        client = FakeClient([[2500] * 80, tilted(10)])
        now = datetime(2026, 12, 3, 9, 17, tzinfo=UTC)
        self.issue(now, client=client, ab=True)
        memory = self.ledger.get("keno-forecasts", "keno-2026-12-04-b")["memory"]
        self.assertEqual(memory["cases"], 1)  # only the 2 December case was closed before the 3rd morning
        self.assertEqual(len(memory["evaluation_ids"]), 1)
        self.assertEqual(memory["sha256"], keno.build_memory(self.ledger, now)["sha256"])
        self.assertIn("1 lezárt saját előrejelzés", memory["text"])
        self.assertAlmostEqual(memory["mean_deviation"], 0.01 ** 2)

    def test_a_and_b_are_compared_on_paired_live_days_with_the_cost_shown(self):
        client = FakeClient([tilted(100), tilted(50)])
        self.run_ab(client)
        self.publish(NOW + timedelta(minutes=3))
        self.result_day()
        text = keno.report(self.ledger, datetime(2026, 12, 3, 9, 0, tzinfo=UTC))
        self.assertIn("Közös húzások száma: 1", text)
        self.assertIn("30 közös nap alatt az eredmény csak működési próba", text)
        self.assertIn("| reference | `reference` | 1 | 0.187500 | +0.000000 |", text)


class MemoryHitCountTests(KenoCase):
    def test_the_b_memory_carries_the_ten_number_hit_counts_and_the_random_expectation(self):
        self.load_history()
        client = FakeClient([[2500] * 80, tilted(100)])
        self.issue(NOW, client=client, ab=True)
        self.publish(NOW + timedelta(minutes=3))
        self.result_day(TARGET, numbers_for(70), now=NOW + timedelta(days=1, hours=1))
        hits = next(item["top10_hits"] for item in self.ledger.records("keno-evaluations") if item["variant"] == "b")
        memory = keno.build_memory(self.ledger, NOW + timedelta(days=2))
        self.assertEqual((memory["cases"], memory["mean_top10_hits"], memory["recent_top10_hits"]),
                         (1, float(hits), [hits]))
        self.assertEqual(memory["version"], 2)
        self.assertIn("2,50", memory["text"])
        self.assertIn(f"találatszámai: {hits}", memory["text"])
        empty = keno.build_memory(keno.KenoLedger(Path(self.folder.name) / "other"), NOW)
        self.assertEqual((empty["cases"], empty["mean_top10_hits"], empty["recent_top10_hits"]), (0, None, []))

    def test_a_keeps_its_series_while_b_starts_a_new_one_when_the_memory_changes(self):
        model = {"provider": "p", "model": "m", "output_format": "json_object", "prompt_sha256": "x"}
        self.assertEqual(keno.series_id("a", model), identifier(["a", "p", "m", "json_object", "x", 1])[:16])
        self.assertEqual(keno.series_id("b", model),
                         identifier(["b", "p", "m", "json_object", "x", keno.MEMORY_VERSION])[:16])
        self.assertNotEqual(keno.series_id("b", model), identifier(["b", "p", "m", "json_object", "x", 1])[:16])


class RepeatedAttemptTests(KenoCase):
    def test_three_daily_attempts_publish_one_forecast_per_variant_and_call_the_model_once(self):
        self.load_history()
        client = FakeClient([[2500] * 80, tilted()])
        for hour in (9, 13, 18):
            self.issue(datetime(2026, 12, 1, hour, 17, tzinfo=UTC), client=client, ab=True, run_id=f"run{hour}")
        self.assertEqual(client.calls, 2)
        self.assertEqual(len(self.ledger.records("keno-forecasts")), 3)
        self.assertEqual(len(self.ledger.records("keno-requests")), 2)

    def test_a_repeated_import_without_news_leaves_no_extra_report_on_the_same_day(self):
        draws = history(date(2026, 11, 1), 30)
        keno.ingest(self.ledger, html_for(draws), {}, NOW)
        keno.ingest(self.ledger, html_for(draws), {}, NOW + timedelta(hours=4))
        self.assertEqual(len(self.ledger.records("keno-imports")), 1)
        keno.ingest(self.ledger, html_for({**draws, "2026-12-01": numbers_for(9)}), {}, NOW + timedelta(hours=5))
        self.assertEqual(len(self.ledger.records("keno-imports")), 2)  # a new draw is news

    def test_the_report_file_is_rewritten_only_when_more_than_the_timestamp_changes(self):
        path = Path(self.folder.name) / "README.md"
        keno.write_if_changed(path, "# A\n\nKészült: 1\n")
        keno.write_if_changed(path, "# A\n\nKészült: 2\n")
        self.assertIn("Készült: 1", path.read_text(encoding="utf-8"))
        keno.write_if_changed(path, "# B\n\nKészült: 3\n")
        self.assertIn("# B", path.read_text(encoding="utf-8"))


class ReplayTests(KenoCase):
    def test_replay_sees_only_earlier_dated_rows_and_is_labelled_historical(self):
        draws = history(date(2026, 1, 1), 40)
        seen_sizes = []

        def spy(past, day):
            seen_sizes.append(len(past))
            self.assertTrue(all(earlier < day for earlier in past))
            return [2500] * 80

        result = keno.replay(draws, spy)
        self.assertEqual(seen_sizes, list(range(40)))
        self.assertEqual((result["label"], result["mean_brier"], result["mean_deviation"]), ("történeti", 0.1875, 0.0))

    def test_a_frequency_chaser_shows_a_positive_cost_on_independent_draws(self):
        draws = history(date(2026, 1, 1), 60)

        def chaser(past, day):
            recent = sorted(past)[-30:]
            counts = [0] * 80
            for earlier in recent:
                for number in past[earlier]:
                    counts[number - 1] += 1
            mean = sum(counts) / 80 or 1
            raw = [min(3500, max(1500, 2500 + int((count - mean) * 400))) for count in counts]
            step = 1 if sum(raw) < keno.TOTAL_BP else -1
            index = 0
            while sum(raw) != keno.TOTAL_BP:  # spread the rounding remainder one basis point at a time
                raw[index % 80] += step
                index += 1
            return raw

        result = keno.replay({day: numbers for day, numbers in draws.items()}, chaser)
        self.assertGreater(result["mean_deviation"], 0.0)
        self.assertGreater(result["mean_excess_brier"], 0.0)

    def test_the_replay_command_writes_only_a_report_and_no_records(self):
        with tempfile.TemporaryDirectory() as folder, contextlib.redirect_stdout(io.StringIO()) as out:
            with patch.object(sys, "argv", ["keno", "replay", "--html", str(SAMPLE), "--state", folder]):
                self.assertEqual(keno.main(), 0)
            self.assertTrue((Path(folder) / "historical-replay.md").exists())
            self.assertFalse((Path(folder) / "records").exists())
        self.assertIn("Dátum nélküli régi sor (kihagyva): 1", out.getvalue())


class CommandTests(KenoCase):
    def test_a_full_local_cycle_through_the_command_line(self):
        archive = Path(self.folder.name) / "archive.html"
        state = Path(self.folder.name) / "state"
        archive.write_bytes(html_for(history(date(2026, 11, 1), 30)))

        def run(*args):
            with contextlib.redirect_stdout(io.StringIO()):
                with patch.object(sys, "argv", ["keno", *args]):
                    return keno.main()

        self.assertEqual(run("run", "--state", str(state), "--html", str(archive), "--mode", "issue",
                             "--now", "2026-12-01T09:17:00+00:00"), 0)
        ledger = keno.KenoLedger(state)
        forecast_ids = [item["id"] for item in ledger.records("keno-forecasts")]
        self.assertEqual(forecast_ids, ["keno-2026-12-02-reference"])
        keno.record_publication(ledger, forecast_ids, "d" * 40, datetime(2026, 12, 1, 9, 20, tzinfo=UTC), "local")
        archive.write_bytes(html_for({**history(date(2026, 11, 1), 30), "2026-12-02": numbers_for(77)}))
        self.assertEqual(run("run", "--state", str(state), "--html", str(archive), "--mode", "check",
                             "--now", "2026-12-03T00:30:00+00:00"), 0)
        self.assertEqual(run("report", "--state", str(state), "--now", "2026-12-03T00:31:00+00:00"), 0)
        (evaluation,) = ledger.records("keno-evaluations")
        self.assertEqual((evaluation["brier"], evaluation["live"]), (0.1875, True))
        self.assertIn("| reference | `reference` | 1 | 0.187500 |", (state / "README.md").read_text(encoding="utf-8"))

    def test_an_unreachable_source_does_not_create_results_or_losing_scores(self):
        state = Path(self.folder.name) / "state"
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            with patch.object(keno, "fetch", side_effect=OSError("network down")):
                with patch.object(sys, "argv", ["keno", "run", "--state", str(state), "--mode", "check",
                                                "--now", "2026-12-03T00:30:00+00:00"]):
                    self.assertEqual(keno.main(), 1)
        ledger = keno.KenoLedger(state)
        self.assertEqual((ledger.records("keno-results"), ledger.records("keno-evaluations")), ([], []))

    def test_the_keno_module_is_isolated_from_the_pipeline_and_the_weather_lab(self):
        source = (ROOT / "adam" / "keno.py").read_text(encoding="utf-8")
        tree = ast.parse(source)
        local = {node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom) and node.level}
        self.assertTrue(local <= {"core", "model"}, local)
        for path in (ROOT / "adam").glob("*.py"):
            if path.name == "keno.py":
                continue
            imports = {node.module or "" for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
                       if isinstance(node, ast.ImportFrom)}
            self.assertNotIn("keno", imports, path.name)
        self.assertEqual(identifier(["x"]), identifier(["x"]))


if __name__ == "__main__":
    unittest.main()
