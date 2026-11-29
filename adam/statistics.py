from collections import defaultdict

from .core import (
    HORIZONS,
    IDENTIFIER,
    ROOT,
    TOPICS,
    identifier,
    instant,
    read_json,
    timestamp,
)
from .evaluation import current_evaluations
from .memory import MAX_ENTRIES, memory_candidates, rank_memory

RANKERS = ("word_overlap", "tfidf")
CASES = ROOT / "evals" / "memory_relevance.json"


def load_memory_cases(path=CASES):
    cases = read_json(path)
    seen = set()
    if not isinstance(cases, list) or not cases:
        raise ValueError("Memory benchmark requires labeled queries")
    for case in cases:
        key, refs = case["id"], case["relevant_ids"]
        if (not IDENTIFIER.fullmatch(key) or key in seen or case["topic"] not in TOPICS
                or not IDENTIFIER.fullmatch(case["source_id"]) or not case["query"].strip()
                or not isinstance(refs, list) or not refs or len(set(refs)) != len(refs)
                or any(not IDENTIFIER.fullmatch(ref) for ref in refs)):
            raise ValueError("Invalid memory benchmark query or reference")
        instant(case["as_of"])
        seen.add(key)
    return cases


def run_memory_evaluation(ledger, now, cases):
    from sklearn import __version__

    results = []
    skipped = []
    corpora = {}
    for case in cases:
        topic, cutoff = case["topic"], instant(case["as_of"])
        if cutoff > now:
            skipped.append({"id": case["id"], "reason": "future_cutoff"})
            continue
        if (topic, cutoff) not in corpora:
            corpora[topic, cutoff] = memory_candidates(ledger, topic, cutoff)
        candidates = corpora[topic, cutoff]
        relevant = set(case["relevant_ids"])
        missing = relevant.difference(row[3] for row in candidates)
        if missing:
            skipped.append({"id": case["id"], "reason": "missing_references", "missing_ids": sorted(missing)})
            continue
        methods = {}
        for method in RANKERS:
            ranked = rank_memory(candidates, case["query"], case["source_id"], ranker=method)
            ids = [row["observation_id"] if row["kind"] == "observation" else row["evaluation_id"] for row in ranked]
            hits = [position for position, key in enumerate(ids, 1) if key in relevant]
            methods[method] = {"returned_ids": ids, "recall": len(hits) / len(relevant),
                               "reciprocal_rank": 1 / hits[0] if hits else 0.0}
        results.append({"id": case["id"], "available_records": len(candidates), "methods": methods})
    count = len(results)
    metrics = {
        method: {name: round(sum(row["methods"][method][field] for row in results) / count, 6)
                 for name, field in (("recall_at_k", "recall"), ("mrr_at_k", "reciprocal_rank"))}
        for method in RANKERS
    } if count else {}
    record = {"checked_at": timestamp(now), "protocol_version": 1, "sklearn_version": __version__,
              "cases_digest": identifier(cases), "k": MAX_ENTRIES, "evaluated_queries": count,
              "skipped": skipped, "metrics": metrics, "queries": results}
    key = identifier(record)
    ledger.put("memory-evaluations", key, record)
    return ledger.get("memory-evaluations", key)


def forecast_diagnostics(ledger, now):
    from numpy import bincount, linspace, searchsorted
    from sklearn import __version__
    from sklearn.calibration import calibration_curve
    from sklearn.metrics import brier_score_loss, log_loss

    groups = defaultdict(list)
    evaluations = current_evaluations(ledger, now)
    for forecast in ledger.records("forecasts"):
        if instant(forecast["issued_at"]) > now:
            continue
        for day in HORIZONS:
            if instant(forecast["deadlines"][str(day)]) <= now:
                groups[day].append((forecast, evaluations.get((forecast["id"], day))))

    bins = linspace(0, 1, 6)
    results = []
    for day in HORIZONS:
        rows = groups[day]
        scored = [(forecast, evaluation) for forecast, evaluation in rows
                  if evaluation and evaluation["outcome"] in {"yes", "no"}]
        checked = sum(evaluation is not None for _, evaluation in rows)
        labels = [int(evaluation["outcome"] == "yes") for _, evaluation in scored]
        result = {"horizon_days": day, "due": len(rows), "scored": len(scored),
                  "unknown": checked - len(scored), "unchecked": len(rows) - checked,
                  "yes": sum(labels), "no": len(labels) - sum(labels),
                  "coverage": round(len(scored) / len(rows), 6) if rows else None,
                  "brier": None, "baseline_brier": None, "log_loss": None,
                  "baseline_log_loss": None, "calibration": []}
        if scored:
            probabilities = [forecast["probabilities"][str(day)] for forecast, _ in scored]
            reference = [forecast["baseline"][str(day)] for forecast, _ in scored]
            result.update(
                brier=round(brier_score_loss(labels, probabilities, pos_label=1), 8),
                baseline_brier=round(brier_score_loss(labels, reference, pos_label=1), 8),
                log_loss=round(log_loss(labels, probabilities, labels=[0, 1]), 8),
                baseline_log_loss=round(log_loss(labels, reference, labels=[0, 1]), 8),
            )
            actual, estimates = calibration_curve(labels, probabilities, n_bins=5)
            counts = bincount(searchsorted(bins[1:-1], probabilities), minlength=5)
            occupied = [index for index, count in enumerate(counts) if count]
            result["calibration"] = [
                {"from": round(float(bins[index]), 1), "through": round(float(bins[index + 1]), 1),
                 "count": int(counts[index]), "mean_probability": round(float(estimate), 8),
                 "observed_rate": round(float(rate), 8)}
                for index, rate, estimate in zip(occupied, actual, estimates, strict=True)
            ]
        results.append(result)
    record = {"checked_at": timestamp(now), "protocol_version": 1, "sklearn_version": __version__,
              "horizons": results}
    key = identifier(record)
    ledger.put("forecast-diagnostics", key, record)
    return ledger.get("forecast-diagnostics", key)
