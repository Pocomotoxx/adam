"""Measure how well the ledger memory finds the records a person marked as relevant.

Two rankers are compared on the same labelled queries, the same time-filtered corpus and the same
result size: word overlap and character n-gram TF-IDF. Both are deterministic and need only the
standard library. Queries that point at a record the corpus does not have at the cutoff are skipped
and listed, so a missing reference never counts as a miss.
"""
from .core import IDENTIFIER, ROOT, TOPICS, identifier, instant, read_json, timestamp
from .memory import MAX_ENTRIES, memory_candidates, rank_memory

RANKERS = ("word_overlap", "tfidf")
CASES = ROOT / "evals" / "memory_relevance.json"
IMPLEMENTATION = "stdlib-char_wb-3-5-tfidf-1"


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
    results, skipped, corpora = [], [], {}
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
    record = {"checked_at": timestamp(now), "protocol_version": 1, "implementation": IMPLEMENTATION,
              "cases_digest": identifier(cases), "k": MAX_ENTRIES, "evaluated_queries": count,
              "skipped": skipped, "metrics": metrics, "queries": results}
    key = identifier(record)
    ledger.put("memory-evaluations", key, record)
    return ledger.get("memory-evaluations", key)
