import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from adam.core import Ledger, instant
from adam.gitops import apply_delta
from adam.harness import (
    CASES,
    TASK,
    HarnessError,
    load_cases,
    run_harness,
    summarize_result,
    task_config,
)
from adam.model import LIGHTNING_MODEL, SCHEMAS, ModelClient
from adam.report import report

NOW = instant("2030-01-02T06:23:00Z")


def benchmark_result(score=0.75, effective=18):
    return {"results": {TASK: {"exact_match,none": score}},
            "n-samples": {TASK: {"original": 18, "effective": effective}},
            "n-shot": {TASK: 0}}


class HarnessTests(unittest.TestCase):
    def test_fixture_and_task_use_balanced_labeled_cases_without_answer_in_input(self):
        digest, count = load_cases(CASES)
        self.assertEqual(count, 18)
        self.assertEqual(len(digest), 64)
        config = task_config(CASES)
        self.assertEqual(config["dataset_kwargs"]["data_files"]["test"], str(CASES))
        self.assertEqual(config["doc_to_target"], "{{answer}}")
        self.assertNotIn("answer", config["doc_to_text"])

    def test_rejects_duplicate_or_unbalanced_input(self):
        raw = CASES.read_text(encoding="utf-8").splitlines()
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "bad.jsonl"
            path.write_text("\n".join([*raw[:-1], raw[0]]), encoding="utf-8")
            with self.assertRaisesRegex(HarnessError, "duplicate"):
                load_cases(path)
            path.write_text("\n".join(raw[:-1]), encoding="utf-8")
            with self.assertRaisesRegex(HarnessError, "balanced"):
                load_cases(path)

    def test_rejects_incomplete_or_nonfinite_metrics(self):
        self.assertEqual(summarize_result(benchmark_result(), 18), {"samples": 18, "exact_match": 0.75})
        for result in (benchmark_result(effective=17), benchmark_result(score=float("inf")), {}):
            with self.subTest(result=result), self.assertRaises(HarnessError):
                summarize_result(result, 18)

    def test_openai_requires_secret_and_does_not_publish_a_placeholder(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {"OPENAI_API_KEY": ""}):
            ledger = Ledger(folder)
            with self.assertRaisesRegex(HarnessError, "OPENAI_API_KEY"):
                run_harness(ledger, "openai", {"model": "test"}, {}, NOW)
            self.assertEqual(ledger.records("lm-evaluations"), [])

    def test_lightning_preset_uses_nim_key_and_direct_structured_answers(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {"NVIDIA_API_KEY": ""}):
            ledger = Ledger(folder)
            with self.assertRaisesRegex(HarnessError, "NVIDIA_API_KEY"):
                run_harness(ledger, "lightning", {}, {}, NOW)
            self.assertEqual(ledger.records("lm-evaluations"), [])
        model = ModelClient({"max_output_tokens": 512}, {}, provider="nvidia-nim", model=LIGHTNING_MODEL,
                            runtime=False)
        params = model.parameters("harness_evidence", "test", "{}", SCHEMAS["harness_evidence"])
        self.assertEqual(params["chat_template_kwargs"], {"enable_thinking": False})

    def test_benchmark_publication_has_its_own_record_type_and_labels_smoke(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            delta = root / "delta"
            ledger = Ledger(root / "state")
            Ledger(delta).put("lm-evaluations", "test-run", {
                "backend": "smoke", "model": "lm-eval dummy", "samples": 18, "exact_match": 0,
                "harness_version": "0.4.13", "started_at": NOW.isoformat(),
            })
            with self.assertRaisesRegex(ValueError, "Unexpected file"):
                apply_delta(ledger, delta, "collect", NOW)
            apply_delta(ledger, delta, "lm-eval", NOW)
            rendered = report(ledger)
            self.assertIn("Technikai próbafutás", rendered)
            self.assertIn("18 feldolgozott eset", rendered)
            self.assertNotIn("0.0% pontos egyezés", rendered)


if __name__ == "__main__":
    unittest.main()
