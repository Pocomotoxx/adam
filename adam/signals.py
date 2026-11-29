"""Deterministic, model-free reference signals.

These run in the shadow of ADAM: they are computed on the fly from the ledger for the
observer report, stored nowhere, and read by nothing in the pipeline. Only the standard
library is used and the bootstrap has a fixed seed, so a report is reproducible.

The reference forecaster is a walk-forward Beta-binomial rate per (source, horizon),
shrunk toward the topic base rate. For every scored case it only uses outcomes that
were already checked when that forecast was issued, so there is no leakage.
"""
import random

from .core import HORIZONS, instant

PRIOR_STRENGTH = 4
BLEND = 0.5
BOOTSTRAP = 1000
MIN_CLUSTERS = 10
MIN_CASES = 30
SEED = 42
BINS = ((0.0, 1 / 3), (1 / 3, 2 / 3), (2 / 3, 1.0001))


def brier(probability, outcome):
    return (probability - outcome) ** 2


def scored_cases(forecasts, evaluations):
    known = {item["id"]: item for item in forecasts}
    return [(item, known[item["forecast_id"]]) for item in evaluations
            if item["outcome"] in {"yes", "no"} and item["forecast_id"] in known]


def walk_forward(forecasts, evaluations):
    """One row per scored (forecast, horizon) with the model, base-rate, reference and blend."""
    cases = scored_cases(forecasts, evaluations)
    rows = []
    for item, forecast in cases:
        day = item["horizon_days"]
        issued = instant(forecast["issued_at"])
        source = forecast["event"]["source_id"]
        history = [(other, earlier) for other, earlier in cases
                   if other["horizon_days"] == day and instant(other["checked_at"]) <= issued]
        same_source = [other for other, earlier in history if earlier["event"]["source_id"] == source]
        hits = sum(other["outcome"] == "yes" for other in same_source)
        topic_rate = forecast["baseline"][str(day)]
        reference = (hits + PRIOR_STRENGTH * topic_rate) / (len(same_source) + PRIOR_STRENGTH)
        model = forecast["probabilities"][str(day)]
        rows.append({
            "forecast_id": forecast["id"], "horizon": day, "outcome": int(item["outcome"] == "yes"),
            "model": model, "topic_rate": topic_rate, "reference": reference,
            "blend": BLEND * model + (1 - BLEND) * reference, "source_history": len(same_source),
        })
    return rows


def bootstrap_interval(rows, key):
    """95% interval for the mean paired Brier difference (model minus reference), resampling
    whole forecasts because the horizons of one forecast are not independent."""
    clusters = {}
    for row in rows:
        clusters.setdefault(row["forecast_id"], []).append(
            brier(row["model"], row["outcome"]) - brier(row[key], row["outcome"]))
    if len(clusters) < MIN_CLUSTERS:
        return None
    groups = list(clusters.values())
    rng = random.Random(SEED)
    means = []
    for _ in range(BOOTSTRAP):
        sample = [value for group in rng.choices(groups, k=len(groups)) for value in group]
        means.append(sum(sample) / len(sample))
    means.sort()
    return (round(means[int(0.025 * BOOTSTRAP)], 4), round(means[int(0.975 * BOOTSTRAP) - 1], 4))


def block(rows):
    count = len(rows)
    if not count:
        return {"n": 0}

    def mean(key):
        return sum(brier(row[key], row["outcome"]) for row in rows) / count

    result = {"n": count, "forecasts": len({row["forecast_id"] for row in rows}),
              **{key: round(mean(key), 4) for key in ("model", "topic_rate", "reference", "blend")}}
    result["model_minus_reference"] = round(result["model"] - result["reference"], 4)
    result["interval"] = bootstrap_interval(rows, "reference")
    return result


def reliability(rows):
    table = []
    for low, high in BINS:
        chosen = [row for row in rows if low <= row["model"] < high]
        table.append({
            "range": f"{low:.2f}–{min(high, 1):.2f}", "n": len(chosen),
            "predicted": round(sum(row["model"] for row in chosen) / len(chosen), 3) if chosen else None,
            "observed": round(sum(row["outcome"] for row in chosen) / len(chosen), 3) if chosen else None,
        })
    return table


def summarize(rows):
    return {"overall": block(rows), "by_horizon": {day: block([row for row in rows if row["horizon"] == day])
                                                   for day in HORIZONS},
            "reliability": reliability(rows), "minimum_cases": MIN_CASES}
