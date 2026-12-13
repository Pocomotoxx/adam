import ast
import unittest

from adam import model, rps
from adam.core import ROOT


class Fake:
    def __init__(self, answer=None, error=None):
        self.answer, self.error, self.seen = answer, error, []

    def call(self, role, data):
        self.seen.append((role, data))
        if self.error:
            raise self.error
        return self.answer


GOOD = {"ko": 0.5, "papir": 0.3, "ollo": 0.2, "move": "papir", "reasoning": "a kő gyakori"}


class RpsTests(unittest.TestCase):
    def test_paper_beats_rock_and_the_best_reply_follows_the_prediction(self):
        self.assertEqual(rps.outcome(1, 0), 1)
        self.assertEqual(rps.outcome(0, 1), -1)
        self.assertEqual(rps.best_reply([0.8, 0.1, 0.1]), 1)

    def test_neither_variant_sees_the_round_it_predicts(self):
        clients = {v: Fake(GOOD) for v in rps.VARIANTS}
        rps.play(clients, 2, warmup=50)
        moves = rps.opponent_moves(52, 7)
        summary = clients["summary"].seen[0][1]
        self.assertEqual(summary["rounds_seen"], 50)
        self.assertEqual(summary["last_opponent_moves"], [rps.MOVES[m] for m in moves[30:50]])
        self.assertNotIn("totals", clients["recent"].seen[0][1])

    def test_all_three_players_are_scored_on_the_same_rounds(self):
        rows, stopped = rps.play({v: Fake(GOOD) for v in rps.VARIANTS}, 3, warmup=50)
        self.assertIsNone(stopped)
        self.assertEqual(len(rows), 9)
        for number in (1, 2, 3):
            self.assertEqual(len({r["opponent"] for r in rows if r["round"] == number}), 1)
        self.assertIn("| recent | 3 |", rps.table(rows, stopped))

    def test_a_rate_limit_ends_the_match(self):
        clients = {"summary": Fake(error=RuntimeError("http_429")), "recent": Fake(GOOD)}
        rows, stopped = rps.play(clients, 5, warmup=50)
        self.assertEqual((stopped, len(rows), clients["recent"].seen), ("http_429", 1, []))

    def test_a_bad_answer_is_logged_and_the_round_is_not_compared(self):
        clients = {"summary": Fake({**GOOD, "ko": 0.9}), "recent": Fake(GOOD)}
        rows, stopped = rps.play(clients, 1, warmup=50)
        self.assertIsNone(stopped)
        self.assertEqual([r["player"] for r in rows if "error" in r], ["summary"])
        self.assertIn("| summary | 0 |", rps.table(rows, stopped))

    def test_the_schema_matches_the_moves(self):
        self.assertEqual(set(model.SCHEMAS["rps"]["properties"]), {*rps.MOVES, "move", "reasoning"})

    def test_the_lab_is_isolated(self):
        source = (ROOT / "adam" / "rps.py").read_text(encoding="utf-8")
        local = {n.module for n in ast.walk(ast.parse(source)) if isinstance(n, ast.ImportFrom) and n.level}
        self.assertTrue(local <= {"core", "model"}, local)


if __name__ == "__main__":
    unittest.main()
