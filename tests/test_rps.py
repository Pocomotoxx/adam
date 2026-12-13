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

    def test_neither_variant_sees_the_round_it_predicts_or_any_count(self):
        clients = {v: Fake(GOOD) for v in rps.VARIANTS}
        rps.play(clients, 4, warmup=150)
        moves = rps.opponent_moves(154, rps.SEED, rps.switch_index(4, 150))
        for variant, seen in rps.SEEN.items():
            data = clients[variant].seen[0][1]
            self.assertEqual(data, {"opponent_moves": "".join(rps.MOVES[m][0] for m in moves[150 - seen:150])})

    def test_the_opponent_switches_habit_at_the_switch(self):
        moves = rps.opponent_moves(4000, 1, 2000)
        def share(start, step):
            return sum(moves[i] == (moves[i - 1] + step) % 3 for i in range(start, start + 1900)) / 1900
        self.assertGreater(share(1, 1), 0.65)
        self.assertGreater(share(2050, 2), 0.65)

    def test_every_player_is_scored_on_the_same_rounds(self):
        rows, stopped = rps.play({v: Fake(GOOD) for v in rps.VARIANTS}, 4, warmup=50)
        self.assertIsNone(stopped)
        self.assertEqual(len(rows), 16)
        self.assertEqual([r["switched"] for r in rows if r["player"] == "markov"], [False, False, True, True])
        self.assertIn("| long | window |", rps.table(rows, stopped))

    def test_a_rate_limit_ends_the_match(self):
        clients = {"long": Fake(error=RuntimeError("http_429")), "short": Fake(GOOD)}
        rows, stopped = rps.play(clients, 5, warmup=50)
        self.assertEqual((stopped, len(rows), clients["short"].seen), ("http_429", 1, []))

    def test_a_bad_answer_is_logged_and_the_round_is_not_compared(self):
        clients = {"long": Fake({**GOOD, "ko": 0.9}), "short": Fake(GOOD)}
        rows, stopped = rps.play(clients, 1, warmup=50)
        self.assertIsNone(stopped)
        self.assertEqual([r["player"] for r in rows if "error" in r], ["long"])
        self.assertIn("| long | long | – (0) |", rps.table(rows, stopped))

    def test_the_schema_matches_the_moves(self):
        self.assertEqual(set(model.SCHEMAS["rps"]["properties"]), {*rps.MOVES, "move", "reasoning"})

    def test_the_lab_is_isolated(self):
        source = (ROOT / "adam" / "rps.py").read_text(encoding="utf-8")
        local = {n.module for n in ast.walk(ast.parse(source)) if isinstance(n, ast.ImportFrom) and n.level}
        self.assertTrue(local <= {"core", "model"}, local)


if __name__ == "__main__":
    unittest.main()
