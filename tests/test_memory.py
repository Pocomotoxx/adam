import ast
import os
import tempfile
import unittest
from collections import Counter
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

from adam.core import ROOT, Ledger, instant, timestamp
from adam.gitops import apply_delta
from adam.harness import HarnessError, run_harness
from adam.memory import char_ngrams, rank_memory, tfidf_scores
from adam.memory_eval import load_memory_cases, run_memory_evaluation
from adam.model import LIGHTNING_MODEL, SCHEMAS, ModelClient

NOW = instant("2026-12-20T12:00:00Z")
KNOWN = instant("2030-01-01T00:00:00Z")


def candidate(title, source, key):
    return (title, source, KNOWN, key, {"kind": "observation", "observation_id": key})


class TfidfTests(unittest.TestCase):
    def test_character_ngrams_stay_inside_padded_words(self):
        self.assertEqual(char_ngrams("ab"), Counter({" ab": 1, "ab ": 1, " ab ": 1}))  # a short word stops at its own length
        self.assertEqual(char_ngrams(""), Counter())
        self.assertIn("rch", char_ngrams("orchard"))
        self.assertNotIn("d o", char_ngrams("orchard orchard"))

    def test_scores_rank_similar_spellings_and_are_deterministic(self):
        documents = ["orchard", "lecture", "orchards"]
        scores = tfidf_scores(documents, "orchards")
        self.assertEqual(scores, tfidf_scores(documents, "orchards"))
        self.assertAlmostEqual(scores[2], 1.0)
        self.assertEqual(sorted(range(3), key=lambda index: -scores[index])[:2], [2, 0])
        self.assertTrue(all(0 <= score <= 1.0000001 for score in scores))
        self.assertEqual(tfidf_scores(documents, ""), [0.0, 0.0, 0.0])
        self.assertEqual(tfidf_scores(["", ""], "anything"), [0.0, 0.0])
        self.assertEqual(tfidf_scores([], "anything"), [])

    def test_character_matching_finds_what_word_overlap_misses(self):
        rows = [candidate("orchard", "other", "relevant"), candidate("lecture", "other", "unrelated")]
        self.assertEqual(rank_memory(rows, "orchards", "source", ranker="word_overlap"), [])
        found = rank_memory(rows, "orchards", "source", ranker="tfidf")
        self.assertEqual([entry["observation_id"] for entry in found][:1], ["relevant"])
        with self.assertRaises(ValueError):
            rank_memory(rows, "orchards", "source", ranker="unknown")

    def test_module_needs_only_the_standard_library(self):
        for name in ("memory.py", "memory_eval.py", "experiments.py"):
            tree = ast.parse((ROOT / "adam" / name).read_text(encoding="utf-8"))
            external = {node.module.split(".")[0] for node in ast.walk(tree)
                        if isinstance(node, ast.ImportFrom) and not node.level and node.module}
            external |= {alias.name.split(".")[0] for node in ast.walk(tree) if isinstance(node, ast.Import)
                         for alias in node.names}
            self.assertFalse({"sklearn", "numpy", "scipy"} & external, name)


class MemoryEvaluationTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.ledger = Ledger(self.root / "input", self.root / "delta")

    def observation(self, key, path, source, known):
        self.ledger.put("observations", key, {
            "topic": "technology", "source_id": source, "url": f"https://example.com/{path}",
            "published_through": timestamp(known), "observed_at": timestamp(known)})

    def test_labelled_queries_share_the_cutoff_and_the_corpus_for_both_rankers(self):
        self.assertEqual(len(load_memory_cases()), 9)
        cutoff = NOW - timedelta(days=1)
        self.observation("relevant", "orchard", "alternate", cutoff - timedelta(seconds=1))
        self.observation("unrelated", "lecture", "source", cutoff - timedelta(seconds=1))
        self.observation("future-article", "orchards", "source", cutoff)
        query = {"id": "orchard", "query": "orchards", "topic": "technology", "source_id": "source",
                 "as_of": timestamp(cutoff), "relevant_ids": ["relevant"]}
        result = run_memory_evaluation(self.ledger, NOW, [
            query, {**query, "id": "missing", "relevant_ids": ["future-article"]}])
        self.assertEqual(result["evaluated_queries"], 1)
        self.assertEqual(result["queries"][0]["available_records"], 2)
        self.assertEqual(result["metrics"]["word_overlap"]["recall_at_k"], 0)
        self.assertEqual(result["metrics"]["tfidf"]["mrr_at_k"], 1)
        self.assertEqual(result["skipped"][0]["missing_ids"], ["future-article"])
        self.assertTrue(result["implementation"].startswith("stdlib"))

    def test_bad_cases_are_rejected_and_only_memory_records_can_be_published(self):
        with self.assertRaises(ValueError):
            from adam.memory_eval import load_memory_cases as load
            bad = self.root / "bad.json"
            bad.write_text('[{"id": "x", "topic": "nope", "source_id": "s", "query": "q", "as_of": "2026-01-01T00:00:00Z", '
                           '"relevant_ids": ["a"]}]', encoding="utf-8")
            load(bad)
        run_memory_evaluation(self.ledger, NOW, [])
        published = Ledger(self.root / "published")
        apply_delta(published, self.ledger.output, "memory-eval", NOW)
        self.assertEqual(len(published.records("memory-evaluations")), 1)
        with self.assertRaises(ValueError):
            apply_delta(published, self.ledger.output, "analyze", NOW)


class LightningTests(unittest.TestCase):
    def test_the_preset_needs_the_nim_key_and_switches_thinking_off_only_for_replay_roles(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {"NVIDIA_API_KEY": ""}):
            ledger = Ledger(folder)
            with self.assertRaisesRegex(HarnessError, "NVIDIA_API_KEY"):
                run_harness(ledger, "lightning", {}, {}, NOW)
            self.assertEqual(ledger.records("lm-evaluations"), [])
        model = ModelClient({"max_output_tokens": 512}, {}, provider="nvidia-nim", model=LIGHTNING_MODEL,
                            runtime=False)
        self.assertEqual(model.parameters("harness_evidence", "x", "{}", SCHEMAS["harness_evidence"])
                         ["chat_template_kwargs"], {"enable_thinking": False})
        self.assertEqual(model.parameters("benchmark_judge", "x", "{}", SCHEMAS["benchmark_judge"])
                         ["chat_template_kwargs"], {"enable_thinking": False})
        self.assertNotIn("chat_template_kwargs", model.parameters("analyst", "x", "{}", SCHEMAS["analyst"]))
        other = ModelClient({"max_output_tokens": 512}, {}, provider="nvidia-nim", model="owner/other",
                            runtime=False)
        self.assertNotIn("chat_template_kwargs",
                         other.parameters("harness_evidence", "x", "{}", SCHEMAS["harness_evidence"]))


if __name__ == "__main__":
    unittest.main()
