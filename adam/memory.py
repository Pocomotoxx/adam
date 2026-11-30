import math
from collections import Counter
from datetime import timedelta
from urllib.parse import unquote, urlsplit

from .core import instant, stable_json, timestamp
from .evaluation import current_evaluations, normalize

MAX_ENTRIES = 6
MAX_BYTES = 6000


def terms(text):
    return {word for word in normalize(text).split() if len(word) > 2}


def char_ngrams(text, low=3, high=5):
    """Character n-grams inside word boundaries, padded with a space (the usual "char_wb" scheme)."""
    grams = []
    for word in text.split():
        padded = f" {word} "
        for size in range(low, high + 1):
            offset = 0
            grams.append(padded[offset:offset + size])
            while offset + size < len(padded):
                offset += 1
                grams.append(padded[offset:offset + size])
            if offset == 0:  # a word shorter than the n-gram size is counted once
                break
    return Counter(grams)


def tfidf_scores(documents, query):
    """Cosine similarity of the query to every document with smoothed TF-IDF on character n-grams.

    Standard library only and deterministic: raw term counts, idf = ln((1+n)/(1+df)) + 1 fitted on the
    documents, L2-normalised vectors. Query n-grams unseen in the documents are ignored."""
    counts = [char_ngrams(document) for document in documents]
    scores = [0.0] * len(documents)
    if not query or not any(counts):
        return scores
    frequency = Counter(gram for row in counts for gram in row)
    count = len(documents)
    idf = {gram: math.log((1 + count) / (1 + seen)) + 1 for gram, seen in frequency.items()}

    def vector(row):
        weights = {gram: value * idf[gram] for gram, value in row.items() if gram in idf}
        norm = math.sqrt(sum(weight * weight for weight in weights.values()))
        return {gram: weight / norm for gram, weight in weights.items()} if norm else {}

    wanted = vector(char_ngrams(query))
    for index, row in enumerate(counts):
        scores[index] = sum(weight * wanted.get(gram, 0.0) for gram, weight in vector(row).items())
    return scores


def prior_analyses(ledger, forecast, as_of):
    records = (item for item in ledger.records("analyses")
               if item["topic"] == forecast["topic"] and item["id"] != forecast["analysis_id"]
               and instant(item["analyzed_at"]) < as_of)
    recent = sorted(records, key=lambda item: (instant(item["analyzed_at"]), item["id"]), reverse=True)[:3]
    return [{key: item[key] for key in ("id", "analyzed_at", "conclusion", "uncertainty", "evidence_ids")}
            for item in recent]


def memory_candidates(ledger, topic, as_of, *, exclude_forecast=None, excluded_ids=()):
    excluded_ids = set(excluded_ids)
    candidates = []
    for item in ledger.records("observations"):
        if item["topic"] != topic or item["id"] in excluded_ids or not item["published_through"]:
            continue
        known = max(instant(item["observed_at"]), instant(item["published_through"]))
        if known >= as_of:
            continue
        entry = {"kind": "observation", "observation_id": item["id"], "known_at": timestamp(known),
                 "source_id": item["source_id"], "official_url": item["url"],
                 "published_through": item["published_through"]}
        candidates.append((unquote(urlsplit(item["url"]).path), item["source_id"], known, item["id"], entry))

    history = {item["id"]: item for item in ledger.records("forecasts")
               if item["topic"] == topic and item["id"] != exclude_forecast
               and instant(item["issued_at"]) < as_of}
    for (key, day), item in current_evaluations(ledger, as_of - timedelta(microseconds=1)).items():
        checked = instant(item["checked_at"])
        if key not in history or item["outcome"] not in {"yes", "no"}:
            continue
        earlier = history[key]
        event = earlier["event"]
        entry = {"kind": "verified_outcome", "evaluation_id": item["id"], "known_at": item["checked_at"],
                 "forecast_id": key, "event": event, "horizon_days": day,
                 "supersedes_evaluation_id": item["supersedes"], "outcome": item["outcome"],
                 "issued_probability": earlier["probabilities"][str(day)], "brier": item["brier"],
                 "official_evidence": item["evidence"]}
        candidates.append((event["subject"], event["source_id"], checked, item["id"], entry))
    return candidates


def rank_memory(candidates, query, source_id, *, ranker="word_overlap"):
    if ranker == "tfidf":
        scores = tfidf_scores([normalize(candidate[0]) for candidate in candidates], normalize(query))
    elif ranker == "word_overlap":
        query_terms = terms(query)
        scores = [len(query_terms & terms(candidate[0])) for candidate in candidates]
    else:
        raise ValueError(f"Unknown memory ranking method: {ranker}")
    ranked = [((score, source == source_id, known, key), entry)
              for score, (_, source, known, key, entry) in zip(scores, candidates, strict=True)
              if score or source == source_id]
    selected = []
    for _, entry in sorted(ranked, key=lambda candidate: candidate[0], reverse=True):
        if len(stable_json([*selected, entry]).encode("utf-8")) <= MAX_BYTES:
            selected.append(entry)
        if len(selected) == MAX_ENTRIES:
            break
    return selected


def recall(ledger, forecast, as_of, *, ranker="word_overlap"):
    event = forecast["event"]
    candidates = memory_candidates(ledger, forecast["topic"], as_of, exclude_forecast=forecast["id"],
                                   excluded_ids=forecast["evidence_ids"])
    return rank_memory(candidates, event["subject"], event["source_id"], ranker=ranker)
