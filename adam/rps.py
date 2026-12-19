"""Rock-paper-scissors lab: does a model notice when an opponent's habit changes?

The opponent is synthetic: it mostly answers its own previous move the same way (70%), and after
five rounds of the match it switches to the other direction. Its moves depend only on its own previous move,
so every predictor can be scored on exactly the same rounds:

  * markov  an algorithm that has counted all the rounds so far (slow to forget),
  * window  the same counting over the last 30 rounds only,
  * long    the model, given the last 100 raw moves and no table,
  * short   the model, given the last 20 raw moves.

A warm-up of 1000 rounds costs nothing; the model is called only for the rounds after it. Nothing is
committed anywhere: the log is printed and written to a local file. This module imports only `core`
and `model` (lazily).

    python -m adam.rps --rounds 20 --out rps.jsonl

Character mode (`--ab`): the same model plays under different standing instructions (a "character"),
on several opponent sequences (seeds), and every character sees exactly the same rounds. The report
is the paired Brier difference to the neutral character with a 95% interval across seeds, next to
the expectation written down in EXPECTED before any run. The seeds come in two sets: tune on `main`,
confirm a winner on `holdout`, never the other way round.

    python -m adam.rps --ab --seeds main --out rps_ab.jsonl
"""
import argparse
import json
import os
import random
import time
from concurrent.futures import ThreadPoolExecutor
from math import sqrt
from pathlib import Path

from .core import ROOT, atomic_text, read_json

MOVES = ("ko", "papir", "ollo")
WARMUP = 1000
SEEN = {"long": 100, "short": 20}
WINDOW = 30
HABIT = 0.7
SWITCH_AFTER = 5                # rounds with the first habit; the rest of the match shows who notices
SEED = 16                        # in 40 rounds the opponent follows its habit 4 of 5 times before and 25 of 35 after the switch
ROUNDS = 40                     # two model calls a round, so 80 calls
PAUSE_SECONDS = 0.5             # a short pause between calls; the main provider has no tight request limit
MAX_OUTPUT_TOKENS = 4000         # room for a short answer even when the model reasons first
VARIANTS = ("long", "short")
BASELINES = ("markov", "window")

# Character mode. Instructions describe a way of looking, not a calculation to carry out: a recipe
# would turn the model into the algorithm and measure the algorithm instead.
AB_SEEN = 30                     # every character sees the last 30 raw moves
AB_ROUNDS = 40
AB_SEEDS = {"main": tuple(range(101, 109)), "holdout": tuple(range(201, 209))}
CHARACTERS = {
    "semleges": "",
    "statisztikus": ("Karakter: szigorú statisztikus vagy. Csak azt tekintsd bizonyítéknak, ami a lépésekből "
                     "megbízhatóan kiolvasható, a valószínűségeidet a minta méretéhez mérten óvatosan add meg, "
                     "és ne higgy egy rövid sorozatnak."),
    "valtasvadasz": ("Karakter: változásvadász vagy. Mindig vesd össze az utolsó tíz lépést a korábbiakkal; "
                     "ha a mintázat megváltozott, a frissebb szakaszra támaszkodj, ne a régire."),
    "szkeptikus": ("Karakter: szkeptikus vagy. Számolj azzal, hogy az ellenfél lépései akár teljesen véletlenek "
                   "is lehetnek; csak erős, ismétlődő mintázat esetén térj el az egyenlő valószínűségektől, "
                   "és akkor is mérsékelten."),
}
# Written down before the first run (see the commit time). Brier of the character minus Brier of the
# neutral one after the switch: negative means better. The reasons are guesses, not results.
EXPECTED = {
    "statisztikus": (-0.02, "óvatosabb számok kevesebb nagy hibát adnak, de lassabban követi a váltást"),
    "valtasvadasz": (-0.04, "a váltás utáni körökben a friss szakasz a döntő"),
    "szkeptikus": (0.00, "az egyenlő eloszlás felé húz: a vak tippnél (0,667) nem lehet sokkal rosszabb, de a jelet is eldobja"),
}
T95 = {1: 12.706, 2: 4.303, 3: 3.182, 4: 2.776, 5: 2.571, 6: 2.447, 7: 2.365, 8: 2.306, 9: 2.262,
       10: 2.228, 11: 2.201, 12: 2.179, 13: 2.160, 14: 2.145, 15: 2.131}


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


def switch_index(rounds, warmup=WARMUP):
    """The first round played with the new habit."""
    return warmup + min(SWITCH_AFTER, rounds // 2)


def opponent_moves(count, seed, switch):
    """After its own move m the opponent plays m+1 (from `switch` on: m+2) with probability HABIT."""
    rng, moves = random.Random(seed), []
    for index in range(count):
        weights = [1.0, 1.0, 1.0]
        if moves:
            favourite = (moves[-1] + (1 if index < switch else 2)) % 3
            weights = [HABIT if m == favourite else (1 - HABIT) / 2 for m in range(3)]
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
    """The raw moves one model variant sees, oldest first. No counts, and never the round to predict."""
    return {"opponent_moves": "".join(MOVES[m][0] for m in history[-SEEN[variant]:])}


def read_answer(answer):
    values = [float(answer[name]) for name in MOVES]
    total = sum(values)
    if any(v < 0 for v in values) or not 0.95 <= total <= 1.05 or answer["move"] not in MOVES:
        raise ValueError("bad_probabilities")
    return [v / total for v in values], MOVES.index(answer["move"]), " ".join(str(answer["reasoning"]).split())[:400]


def play(clients, rounds, warmup=WARMUP, seed=SEED, pause=lambda: None):
    """Returns (rows, stopped). A rate limit or a missing key ends the match instead of filling it
    with empty rounds."""
    switch = switch_index(rounds, warmup)
    moves = opponent_moves(warmup + rounds, seed, switch)
    rows = []
    for index in range(warmup, warmup + rounds):
        history, actual = moves[:index], moves[index]
        entries = []
        for player, counted in (("markov", history), ("window", history[-WINDOW:])):
            base = markov(counted)
            entries.append((player, base, best_reply(base), "atmenet-szamlalas"))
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
            rows.append({"round": index - warmup + 1, "player": player, "switched": index >= switch, "prediction": [round(p, 3) for p in prediction],
                         "move": MOVES[move], "why": why, "opponent": MOVES[actual], "result": outcome(move, actual),
                         "brier": round(brier(prediction, actual), 6),
                         "follows_own_prediction": expected(move, prediction) >= max(expected(m, prediction)
                                                                                     for m in range(3)) - 1e-9})
    return rows, None


def character_prompts(prompts):
    """One prompt set per character: the shared rock-paper-scissors prompt plus the character's lines."""
    sets = {}
    for name, extra in CHARACTERS.items():
        sets[name] = {**prompts, "rps": (prompts["rps"] + " " + extra).strip()}
    return sets


def ask(name, client, history):
    try:
        data = {"opponent_moves": "".join(MOVES[m][0] for m in history[-AB_SEEN:])}
        return name, read_answer(client.call("rps", data)), None
    except Exception as error:
        return name, None, str(error)[:80]


def play_ab(clients, rounds, seeds, warmup=WARMUP, pause=lambda: None):
    """Every seed is a separate match. Characters answer in parallel (each has its own client); the
    counters answer from the same history. A rate limit or a missing key ends everything."""
    rows = []
    for seed in seeds:
        switch = switch_index(rounds, warmup)
        moves = opponent_moves(warmup + rounds, seed, switch)
        for index in range(warmup, warmup + rounds):
            history, actual = moves[:index], moves[index]
            entries = []
            for player, counted in (("markov", history), ("window", history[-WINDOW:])):
                base = markov(counted)
                entries.append((player, base, best_reply(base), "atmenet-szamlalas"))
            with ThreadPoolExecutor(max_workers=len(clients)) as pool:
                answers = list(pool.map(lambda name: ask(name, clients[name], history), list(clients)))
            for name, answer, error in answers:
                if error:
                    rows.append({"seed": seed, "round": index - warmup + 1, "player": name, "error": error})
                    if error in {"http_401", "http_402", "http_403", "http_404", "http_429", "missing_api_key"}:
                        return rows, error
                else:
                    entries.append((name, *answer))
            pause()
            for player, prediction, move, why in entries:
                rows.append({"seed": seed, "round": index - warmup + 1, "player": player, "switched": index >= switch,
                             "prediction": [round(p, 3) for p in prediction], "move": MOVES[move], "why": why,
                             "opponent": MOVES[actual], "result": outcome(move, actual),
                             "brier": round(brier(prediction, actual), 6)})
    return rows, None


def paired(rows, player, reference="semleges"):
    """Per seed, the mean Brier difference (player minus reference) over the post-switch rounds both
    answered, then the mean over seeds with a 95% t interval. Returns (mean, half-width, seeds)."""
    cells = {}
    for row in rows:
        if "brier" in row and row["switched"] and row["player"] in (player, reference):
            cells.setdefault((row["seed"], row["round"]), {})[row["player"]] = row["brier"]
    per_seed = {}
    for (seed, _), pair in cells.items():
        if player in pair and reference in pair:
            per_seed.setdefault(seed, []).append(pair[player] - pair[reference])
    means = [sum(v) / len(v) for v in per_seed.values()]
    if not means:
        return None, None, 0
    mean = sum(means) / len(means)
    if len(means) < 2:
        return mean, None, 1
    spread = sqrt(sum((m - mean) ** 2 for m in means) / (len(means) - 1))
    return mean, T95.get(len(means) - 1, 2.0) * spread / sqrt(len(means)), len(means)


def table_ab(rows, stopped, seeds, rounds=AB_ROUNDS):
    scored = [row for row in rows if "brier" in row and row["switched"]]

    def mean_of(player):
        items = [row["brier"] for row in scored if row["player"] == player]
        return f"{sum(items) / len(items):.3f}" if items else "–"

    def wins(player):
        return sum(row["result"] for row in scored if row["player"] == player)

    def cell(player):
        mean, half, count = paired(rows, player)
        if mean is None:
            return "–"
        return f"{mean:+.3f}" + (f" ± {half:.3f}" if half is not None else "") + f" ({count} mag)"

    lines = [f"Váltás utáni Brier (kisebb a jobb, vakon 0,667), {len(seeds)} mag × {rounds} kör. A különbség a semlegeshez "
             "képest magonként párosított, 95%-os sávval.", "",
             "| Játékos | Brier | Különbség a semlegestől | Várt különbség | Győzelem−vereség |", "| --- | --- | --- | --- | --- |"]
    for player in (*CHARACTERS, *BASELINES):
        expected = EXPECTED.get(player)
        lines.append(f"| {player} | {mean_of(player)} | {'–' if player == 'semleges' else cell(player)} | "
                     f"{'–' if expected is None else format(expected[0], '+.2f')} | {wins(player):+d} |")
    for player, (guess, reason) in EXPECTED.items():
        mean, half, _ = paired(rows, player)
        if mean is not None:
            inside = half is not None and abs(mean - guess) <= half
            lines.append(f"- {player}: irány {'egyezik' if mean * guess > 0 or (guess == 0 and abs(mean) <= (half or 0)) else 'nem egyezik'}"
                         f" a várttal, a becslés {'a mért sávon belül van' if inside else 'a mért sávon kívül van'} ({reason}).")
    errors = [row["error"] for row in rows if "error" in row]
    lines += ["", f"Hibás vagy hiányzó modellválasz: {len(errors)}" + (f" ({', '.join(sorted(set(errors)))})" if errors else "")]
    if stopped:
        lines.append(f"A kísérlet idő előtt leállt: {stopped}")
    lines.append("Egy nyertes karaktert csak a másik (holdout) magkészleten szabad megerősíteni; a tippek ott is a mostani, előre leírt becslések.")
    return "\n".join(lines) + "\n"


def table(rows, stopped):
    """Each variant is compared with the two counters on exactly the rounds that variant answered."""
    scored = [row for row in rows if "brier" in row]

    def mean(items):
        return f"{sum(r['brier'] for r in items) / len(items):.3f}" if items else "–"

    lines = ["Brier: kisebb a jobb, vakon 0,667. Zárójelben a válaszolt körök.", "",
             "| Modell | Játékos | Váltás előtt | Váltás után | Győzelem−vereség |", "| --- | --- | --- | --- | --- |"]
    for variant in VARIANTS:
        answered = {row["round"] for row in scored if row["player"] == variant}
        for player in (variant, *BASELINES):
            mine = [row for row in scored if row["player"] == player and row["round"] in answered]
            before = [row for row in mine if not row["switched"]]
            after = [row for row in mine if row["switched"]]
            lines.append(f"| {variant} | {player} | {mean(before)} ({len(before)}) | {mean(after)} ({len(after)}) | "
                         f"{sum(r['result'] for r in mine):+d} |")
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
    parser.add_argument("--ab", action="store_true", help="character mode: several characters on several seeds")
    parser.add_argument("--seeds", choices=tuple(AB_SEEDS), default="main")
    parser.add_argument("--seed-count", type=int, default=0, help="use only the first N seeds of the set")
    args = parser.parse_args()
    from .model import ModelClient
    if args.ab:
        return main_ab(args, ModelClient)
    settings = {**read_json(ROOT / "config" / "settings.json"), "max_calls": args.rounds + 2,
                "max_output_tokens": MAX_OUTPUT_TOKENS}
    prompts = read_json(ROOT / "config" / "prompts.json")
    clients = {v: ModelClient(settings, prompts) for v in VARIANTS}   # the main provider, like the other labs
    model = f"{clients[VARIANTS[0]].provider}/{clients[VARIANTS[0]].name}"
    rows, stopped = play(clients, args.rounds, pause=lambda: time.sleep(PAUSE_SECONDS))
    atomic_text(args.out, "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows))
    text = f"Modell: {model}\n\n{table(rows, stopped)}"
    print(args.out.read_text(encoding="utf-8"))
    print(text)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as handle:
            handle.write(text)
    return 0 if any("brier" in row and row["player"] in VARIANTS for row in rows) else 1


def main_ab(args, model_client):
    seeds = AB_SEEDS[args.seeds][:args.seed_count or None]
    rounds = args.rounds if args.rounds != ROUNDS else AB_ROUNDS
    settings = {**read_json(ROOT / "config" / "settings.json"), "max_calls": len(seeds) * rounds + 2,
                "max_output_tokens": MAX_OUTPUT_TOKENS}
    sets = character_prompts(read_json(ROOT / "config" / "prompts.json"))
    clients = {name: model_client(settings, sets[name]) for name in CHARACTERS}
    first = next(iter(clients.values()))
    rows, stopped = play_ab(clients, rounds, seeds, pause=lambda: time.sleep(PAUSE_SECONDS))
    atomic_text(args.out, "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows))
    usage = [entry for client in clients.values() for entry in getattr(client, "usage_log", [])]
    totals = {key: sum(entry.get(key, 0) for entry in usage) for key in ("prompt_tokens", "completion_tokens")}
    text = (f"Modell: {first.provider}/{first.name}, magkészlet: {args.seeds}, magok: {list(seeds)}\n\n"
            f"{table_ab(rows, stopped, seeds, rounds)}\nHívások: {len(usage)}, bemeneti tokenek: {totals['prompt_tokens']}, "
            f"kimeneti tokenek: {totals['completion_tokens']} (az árat az OpenAI-használatból kell nézni).\n")
    print(args.out.read_text(encoding="utf-8"))
    print(text)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as handle:
            handle.write(text)
    return 0 if any("brier" in row and row["player"] in CHARACTERS for row in rows) else 1


if __name__ == "__main__":
    raise SystemExit(main())
