from collections import defaultdict

from .core import HORIZONS, TOPICS, instant
from .evaluation import brier, current_evaluations
from .model import ModelError, probabilities, public_text


def verified_cases(ledger, entries):
    active = {item["id"]: item for item in current_evaluations(ledger).values()
              if item["outcome"] in {"yes", "no"}}
    cases = []
    seen = set()
    for entry in entries:
        evaluation_id = entry["evaluation_id"]
        if evaluation_id not in active:
            if ledger.get("evaluations", evaluation_id):
                continue  # A corrected outcome retires the earlier example.
            raise ValueError("Training example requires an existing evaluation")
        item = active[evaluation_id]
        forecast = ledger.get("forecasts", item["forecast_id"])
        if entry["topic"] != forecast["topic"] or entry["purpose"] not in {"prompt", "holdout"}:
            raise ValueError("Invalid training example topic or partition")
        if evaluation_id in seen:
            raise ValueError("Duplicate training example")
        seen.add(evaluation_id)
        field = "lesson" if entry["purpose"] == "prompt" else "evidence_at_issue"
        cases.append((forecast, item, {**entry, field: public_text(entry[field], 1200)}))
    prompt = [(forecast, item) for forecast, item, example in cases if example["purpose"] == "prompt"]
    holdout = [forecast for forecast, _, example in cases if example["purpose"] == "holdout"]
    if prompt and holdout and max(instant(item["checked_at"]) for _, item in prompt) >= min(
        instant(forecast["issued_at"]) for forecast in holdout
    ):
        raise ValueError("Prompt outcomes must predate the holdout forecast window")
    return cases


def benchmark(cases, incumbent, candidate, minimum):
    grouped = defaultdict(list)
    for forecast, evaluation, example in cases:
        if example["purpose"] == "holdout":
            grouped[forecast["id"]].append((forecast, evaluation, example))
    for rows in grouped.values():
        if len({entry[2]["evidence_at_issue"] for entry in rows}) != 1:
            raise ValueError("All horizons for a holdout event require the same evidence snapshot")
    models = {"incumbent": incumbent, "candidate": candidate}
    scores = defaultdict(list)
    paired = defaultdict(list)
    for rows in grouped.values():
        forecast, _, example = rows[0]
        prompts = [example["lesson"] for earlier, item, example in cases
                   if earlier["topic"] == forecast["topic"] and example["purpose"] == "prompt"
                   and instant(item["checked_at"]) < instant(forecast["issued_at"])][-3:]
        context = {"topic": forecast["topic"], "fixed_event": forecast["event"],
                   "as_of": forecast["issued_at"], "evidence_at_issue": example["evidence_at_issue"],
                   "verified_examples": prompts}
        answers = {}
        for name, model in models.items():
            try:
                result = model.call("benchmark", context)
                if not result["abstain"]:
                    answers[name] = probabilities(result["probabilities"])
            except (ModelError, ValueError):
                continue
        for _, item, _ in rows:
            day = item["horizon_days"]
            key = (forecast["topic"], day)
            computed = {name: brier(answer[str(day)], item["outcome"]) for name, answer in answers.items()}
            scores[key].append(computed)
            if len(computed) == 2:
                paired[key].append(computed)
    result = []
    for topic in TOPICS:
        for day in HORIZONS:
            rows, common = scores[(topic, day)], paired[(topic, day)]
            count = len(common)
            coverage = {name: sum(name in row for row in rows) for name in models}
            averages = {name: round(sum(row[name] for row in common) / count, 6) if count else None
                        for name in models}
            result.append({
                "topic": topic, "horizon_days": day, "cases": len(rows), "paired": count,
                "coverage_counts": coverage, "paired_brier": averages,
                "passes_gate": bool(count) and count >= minimum and coverage["candidate"] >= coverage["incumbent"]
                and averages["candidate"] < averages["incumbent"],
            })
    return {"minimum_paired_cases_per_group": minimum, "groups": result,
            "candidate_passes": bool(result) and all(row["passes_gate"] for row in result)}
