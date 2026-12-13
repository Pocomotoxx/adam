"""Rock-paper-scissors lab: can a model use what 1000 rounds of play reveal about an opponent?

The opponent is a synthetic habitual player (likes rock, rarely repeats); its moves depend only on
its own previous move, so every predictor can be scored on exactly the same rounds:

  * markov   an algorithm that has counted all the rounds so far (the baseline to beat),
  * summary  the model, given a summary of the whole history plus the last 20 rounds,
  * recent   the model, given only the last 20 rounds.

A warm-up of 1000 rounds costs nothing; the model is called only for the rounds after it. Nothing is
committed anywhere: the log is printed and written to a local file. This module imports only `core`
and `model` (lazily).

    python -m adam.rps --rounds 20 --out rps.jsonl
"""
import argparse
import json
import os
import random
import time
from pathlib import Path

from .core import ROOT, atomic_text, read_json

MOVES = ("ko", "papir", "ollo")
WARMUP = 1000
RECENT = 20
ROUNDS = 20                     # two model calls a round, so 40 calls
PAUSE_SECONDS = 4               # free endpoints limit requests per minute
MAX_OUTPUT_TOKENS = 8000        # a reasoning model can use up the pipeline's 2000 before it answers
DEFAULT_MODEL = "meta/muse-ember-1.1:free"
VARIANTS = ("summary", "recent")


def beats(move):
    return (move + 1) % 3


def outcome(mine, theirs):
    return 0 if mine == theirs else (1 if mine == beats(theirs) else -1)


def expected(move, prediction):
    """Expected wins minus losses of a move against a predicted opponent distribution."""
    return prediction[(move - 1) % 3] - prediction[(move + 1) % 3]


def best_reply(prediction):
    return max(range(3), key=lambda move: expected(move, prediction))


def brier(prediction, actual):
    return sum((p - (i == actual)) ** 2 for i, p in enumerate(prediction))


def opponent_moves(count, seed):
    rng, moves = random.Random(seed), []
    for _ in range(count):
        weights = [0.45, 0.30, 0.25]
        if moves:
            weights[moves[-1]] *= 0.5
        moves.append(rng.choices(range(3), weights)[0])
    return moves


def markov(history):
    """What the opponent did after their own latest move so far (add-one smoothing)."""
    counts = [1, 1, 1]
    for previous, current in zip(history, history[1:]):
        if previous == history[-1]:
            counts[current] += 1
    return [c / sum(counts) for c in counts]


def view(history, variant):
    """What one model variant sees. Neither sees the round it has to predict."""
    data = {"last_opponent_moves": [MOVES[m] for m in history[-RECENT:]]}
    if variant == "summary":
        table = {name: dict.fromkeys(MOVES, 0) for name in MOVES}
        for previous, current in zip(history, history[1:]):
            table[MOVES[previous]][MOVES[current]] += 1
        data.update(rounds_seen=len(history), totals={name: history.count(i) for i, name in enumerate(MOVES)},
                    next_move_after=table)
    return data


def read_answer(answer):
    values = [float(answer[name]) for name in MOVES]
    total = sum(values)
    if any(v < 0 for v in values) or not 0.95 <= total <= 1.05 or answer["move"] not in MOVES:
        raise ValueError("bad_probabilities")
    return [v / total for v in values], MOVES.index(answer["move"]), " ".join(str(answer["reasoning"]).split())[:400]


def play(clients, rounds, warmup=WARMUP, seed=7, pause=lambda: None):
    """Returns (rows, stopped). A rate limit or a missing key ends the match instead of filling it
    with empty rounds."""
    moves = opponent_moves(warmup + rounds, seed)
    rows = []
    for index in range(warmup, warmup + rounds):
        history, actual = moves[:index], moves[index]
        base = markov(history)
        entries = [("markov", base, best_reply(base), "atmenet-szamlalas")]
        for variant in VARIANTS:
            try:
                answer = clients[variant].call("rps", view(history, variant))
                entries.append((variant, *read_answer(answer)))
            except Exception as error:
                reason = str(error)[:80]
                rows.append({"round": index - warmup + 1, "player": variant, "error": reason})
                if reason in {"http_401", "http_402", "http_403", "http_404", "http_429", "missing_api_key"}:
                    return rows, reason
            pause()
        for player, prediction, move, why in entries:
            rows.append({"round": index - warmup + 1, "player": player, "prediction": [round(p, 3) for p in prediction],
                         "move": MOVES[move], "why": why, "opponent": MOVES[actual], "result": outcome(move, actual),
                         "brier": round(brier(prediction, actual), 6),
                         "follows_own_prediction": expected(move, prediction) >= max(expected(m, prediction)
                                                                                     for m in range(3)) - 1e-9})
    return rows, None


def table(rows, stopped):
    """Each variant is compared with markov on exactly the rounds that variant answered."""
    scored = [row for row in rows if "brier" in row]
    lines = ["| Játékos | Kör | Brier (vakon 0,667) | Markov Brier ugyanott | Győzelem−vereség | Markov ugyanott |",
             "| --- | --- | --- | --- | --- | --- |"]
    for variant in VARIANTS:
        mine = {row["round"]: row for row in scored if row["player"] == variant}
        base = [row for row in scored if row["player"] == "markov" and row["round"] in mine]
        if not mine:
            lines.append(f"| {variant} | 0 | – | – | – | – |")
            continue
        lines.append(f"| {variant} | {len(mine)} | {sum(r['brier'] for r in mine.values()) / len(mine):.3f} | "
                     f"{sum(r['brier'] for r in base) / len(base):.3f} | "
                     f"{sum(r['result'] for r in mine.values()):+d} | {sum(r['result'] for r in base):+d} |")
    errors = [row["error"] for row in rows if "error" in row]
    lines += ["", f"Hibás vagy hiányzó modellválasz: {len(errors)}" + (f" ({', '.join(sorted(set(errors)))})" if errors else "")]
    if stopped:
        lines.append(f"A meccs idő előtt leállt: {stopped}")
    lines.append("Ennyi körből nem dönthető el, ki a jobb; ez működési próba.")
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description="ADAM kő-papír-olló labor")
    parser.add_argument("--rounds", type=int, default=ROUNDS, choices=range(1, 101), metavar="1-100")
    parser.add_argument("--out", type=Path, default=Path("rps.jsonl"))
    args = parser.parse_args()
    from .model import ModelClient
    settings = {**read_json(ROOT / "config" / "settings.json"), "max_calls": args.rounds + 2,
                "max_output_tokens": MAX_OUTPUT_TOKENS}
    prompts = read_json(ROOT / "config" / "prompts.json")
    model = os.environ.get("ADAM_RPS_MODEL_ID") or DEFAULT_MODEL
    clients = {v: ModelClient(settings, prompts, provider="openrouter", model=model) for v in VARIANTS}
    rows, stopped = play(clients, args.rounds, pause=lambda: time.sleep(PAUSE_SECONDS))
    atomic_text(args.out, "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows))
    text = f"Modell: {model}\n\n{table(rows, stopped)}"
    print(args.out.read_text(encoding="utf-8"))
    print(text)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as handle:
            handle.write(text)
    return 0 if any("brier" in row and row["player"] in VARIANTS for row in rows) else 1


if __name__ == "__main__":
    raise SystemExit(main())
