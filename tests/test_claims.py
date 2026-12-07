import ast
import json
import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path

from adam import observer
from adam.claims import check
from adam.core import ROOT, Ledger
from adam.pipeline import Pipeline

HEX = "0123456789abcdef" * 2
OTHER = "fedcba9876543210" * 2


def unsupported(text, context, known=None):
    return check([text], context, known)["unsupported"]


class ClaimTests(unittest.TestCase):
    def test_exact_formatted_and_rounded_numbers_are_supported(self):
        context = {"models": 3731, "share": 12.34, "ratio": 0.25, "big": 2134567}
        for text in ("3731 modell", "3 731 modell", "3 731 modell", "kb. 3700 modell",
                     "12,3% részesedés", "12.34 százalék", "25% valószínűség", "2,1 millió", "2 134 567"):
            with self.subTest(text=text):
                self.assertEqual(unsupported(text, context), [])

    def test_numbers_missing_from_the_context_are_reported(self):
        context = {"models": 3731, "share": 12.34, "big": 2134567}
        for text, token in (("4200 modell", "4200"), ("12,9%", "12,9%"), ("5 millió", "5 millió"),
                            ("kb. 3800 modell", "3800")):
            with self.subTest(text=text):
                self.assertEqual(unsupported(text, context), [token])

    def test_small_whole_numbers_are_ignored_but_years_and_dates_are_checked(self):
        context = {"as_of": "2026-11-29T06:23:00+00:00", "published": "2026-11-24T10:00:00+00:00"}
        result = check(["7 megfigyelés 3 napon belül, 2026-ban, 2026-11-24 napján"], context)
        self.assertEqual((result["checked"], result["unsupported"]), (2, []))
        wrong = check(["2031-ben, 2026-11-25 napján"], context)
        self.assertEqual(sorted(wrong["unsupported"]), ["2026-11-25", "2031"])

    def test_digits_inside_identifiers_are_not_read_as_numbers(self):
        result = check([f"A(z) {HEX} és {OTHER} megfigyelés"], {"ids": [HEX]}, {HEX})
        self.assertEqual((result["checked"], result["unsupported"], result["unknown_ids"]), (0, [], 1))

    def test_ambiguous_thousands_separator_is_read_both_ways(self):
        self.assertEqual(unsupported("1,000 elem", {"n": 1000}), [])
        self.assertEqual(unsupported("1,000 elem", {"n": 1}), [])
        self.assertEqual(unsupported("2000 elem", {"n": 1}), ["2000"])

    def test_the_models_own_earlier_text_does_not_support_a_number(self):
        context = {"prior_analyses": [{"conclusion": "A mutató 77%."}], "analysis": {"conclusion": "78%"},
                   "observations": [{"title": "79%"}]}
        self.assertEqual(check(["77%, 78% és 79%"], context)["unsupported"], ["77%", "78%"])

    def test_report_is_capped_but_counts_everything(self):
        text = " ".join(str(1000 + 7 * number) for number in range(12))
        result = check([text], {"n": 1})
        self.assertEqual((len(result["unsupported"]), result["unsupported_count"]), (10, 12))

    def test_module_uses_only_regex_decimal_and_the_core_helper(self):
        tree = ast.parse((ROOT / "adam" / "claims.py").read_text(encoding="utf-8"))
        modules = {node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
        modules |= {alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names}
        self.assertEqual(modules, {"re", "decimal", "core"})


class PipelineClaimCheckTests(unittest.TestCase):
    def pipeline(self, directory, **settings):
        return Pipeline(Ledger(Path(directory)), {"sources": [], "datasets": [], **settings},
                        {"version": "test"}, None, [])

    def test_default_mode_reports_unsupported_numbers_without_rejecting(self):
        with tempfile.TemporaryDirectory() as directory:
            result = self.pipeline(directory).claim_check(["A mutató 77%."], {"x": 1}, set())
            self.assertEqual((result["unsupported"], result["unsupported_count"]), (["77%"], 1))

    def test_reject_mode_raises_only_when_something_is_unsupported(self):
        with tempfile.TemporaryDirectory() as directory:
            strict = self.pipeline(directory, claim_check="reject")
            self.assertEqual(strict.claim_check(["A mutató 77%."], {"x": 77}, set())["unsupported"], [])
            with self.assertRaisesRegex(ValueError, "Unsupported claims"):
                strict.claim_check(["A mutató 78%."], {"x": 77}, set())

    def test_a_fault_in_the_check_never_stops_the_pipeline(self):
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as directory, patch("adam.pipeline.check_claims", side_effect=ValueError):
            result = self.pipeline(directory, claim_check="reject").claim_check(["x"], {}, set())
            self.assertEqual((result["error"], result["unsupported_count"]), ("check_failed", 0))


class ObserverClaimTests(unittest.TestCase):
    def test_report_summarizes_flagged_texts_and_warns_when_many_are_flagged(self):
        with tempfile.TemporaryDirectory() as folder:
            for index in range(12):
                issue = index < 6
                path = Path(folder) / "records" / "analyses" / f"2026-07-{index + 1:02d}-ai.json"
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(json.dumps({
                    "id": path.stem, "slot": f"2026-07-{index + 1:02d}", "topic": "ai", "model": "m",
                    "model_provider": "p", "analyzed_at": f"2026-07-{index + 1:02d}T08:00:00+00:00",
                    "forecast_status": "abstained",
                    "claim_check": {"checked": 3, "unsupported": ["77%"] if issue else [],
                                    "unsupported_count": 1 if issue else 0, "unknown_ids": 0}}), encoding="utf-8")
            summary = observer.summarize(folder, [], "", datetime(2026, 7, 20, tzinfo=UTC), 30, 30)
            self.assertEqual({key: summary["claims"][key] for key in ("records", "flagged", "unsupported")},
                             {"records": 12, "flagged": 6, "unsupported": 6})
            self.assertTrue(any("számellenőrző" in item for item in summary["flags"]))
            report = observer.render(summary)
            self.assertIn("## Számellenőrző", report)
            self.assertIn("`77%` (6)", report)


if __name__ == "__main__":
    unittest.main()
