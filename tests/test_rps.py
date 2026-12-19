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

    def test_characters_differ_only_in_their_instruction(self):
        sets = rps.character_prompts({"rps": "alap", "másik": "x"})
        self.assertEqual(sets["semleges"]["rps"], "alap")
        for name, extra in rps.CHARACTERS.items():
            self.assertEqual(sets[name]["rps"], ("alap " + extra).strip())
            self.assertEqual(sets[name]["másik"], "x")

    def test_the_expectations_name_real_characters_and_the_seed_sets_are_disjoint(self):
        self.assertTrue(set(rps.EXPECTED) <= set(rps.CHARACTERS) - {"semleges"})
        self.assertFalse(set(rps.AB_SEEDS["main"]) & set(rps.AB_SEEDS["holdout"]))

    def test_every_character_sees_the_same_raw_moves_and_the_same_rounds(self):
        clients = {name: Fake(GOOD) for name in rps.CHARACTERS}
        rows, stopped = rps.play_ab(clients, 6, (101, 102), warmup=50)
        self.assertIsNone(stopped)
        seen = [[data for _, data in client.seen] for client in clients.values()]
        self.assertTrue(all(s == seen[0] for s in seen))
        self.assertTrue(all(len(d["opponent_moves"]) == rps.AB_SEEN for d in seen[0]))
        self.assertEqual(len(seen[0]), 12)
        cells = {(r["seed"], r["round"]) for r in rows if r["player"] == "semleges"}
        self.assertEqual({(r["seed"], r["round"]) for r in rows if r["player"] == "szkeptikus"}, cells)

    def test_different_seeds_give_different_opponents(self):
        clients = {name: Fake(GOOD) for name in rps.CHARACTERS}
        rows, _ = rps.play_ab(clients, 8, (101, 102), warmup=50)
        by_seed = {s: [r["opponent"] for r in rows if r["seed"] == s and r["player"] == "window"] for s in (101, 102)}
        self.assertNotEqual(by_seed[101], by_seed[102])

    def test_the_paired_difference_is_per_seed_and_has_an_interval(self):
        rows = []
        for seed, (a, b) in {1: (0.5, 0.6), 2: (0.4, 0.7), 3: (0.6, 0.6)}.items():
            for round_ in (1, 2):
                rows.append({"seed": seed, "round": round_, "player": "semleges", "switched": True, "brier": a})
                rows.append({"seed": seed, "round": round_, "player": "szkeptikus", "switched": True, "brier": b})
        mean, half, seeds = rps.paired(rows, "szkeptikus")
        self.assertAlmostEqual(mean, (0.1 + 0.3 + 0.0) / 3)
        self.assertEqual(seeds, 3)
        self.assertGreater(half, 0)
        self.assertEqual(rps.paired(rows, "valtasvadasz")[2], 0)

    def test_pre_switch_rounds_are_not_in_the_paired_difference(self):
        rows = [{"seed": 1, "round": 1, "player": "semleges", "switched": False, "brier": 0.1},
                {"seed": 1, "round": 1, "player": "szkeptikus", "switched": False, "brier": 0.9}]
        self.assertEqual(rps.paired(rows, "szkeptikus")[0], None)

    def test_a_rate_limit_ends_the_character_experiment(self):
        clients = {name: Fake(error=RuntimeError("http_429")) for name in rps.CHARACTERS}
        rows, stopped = rps.play_ab(clients, 3, (101,), warmup=50)
        self.assertEqual(stopped, "http_429")

    def test_the_character_report_shows_the_expectation_and_the_measurement(self):
        clients = {name: Fake(GOOD) for name in rps.CHARACTERS}
        rows, stopped = rps.play_ab(clients, 6, (101, 102, 103), warmup=50)
        text = rps.table_ab(rows, stopped, (101, 102, 103))
        for name in rps.CHARACTERS:
            self.assertIn(f"| {name} |", text)
        self.assertIn("Várt különbség", text)
        self.assertIn("holdout", text)

    def test_the_lab_is_isolated(self):
        source = (ROOT / "adam" / "rps.py").read_text(encoding="utf-8")
        local = {n.module for n in ast.walk(ast.parse(source)) if isinstance(n, ast.ImportFrom) and n.level}
        self.assertTrue(local <= {"core", "model"}, local)


if __name__ == "__main__":
    unittest.main()
