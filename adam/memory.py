from datetime import timedelta
from urllib.parse import unquote, urlsplit

from .core import instant, stable_json, timestamp
from .evaluation import current_evaluations, normalize

MAX_ENTRIES = 6
MAX_BYTES = 6000


def terms(text):
    return {word for word in normalize(text).split() if len(word) > 2}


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
        from sklearn.feature_extraction.text import TfidfVectorizer
        from sklearn.metrics.pairwise import cosine_similarity

        documents = [normalize(candidate[0]) for candidate in candidates]
        scores = [0] * len(candidates)
        if normalize(query) and any(documents):
            vectorizer = TfidfVectorizer(analyzer="char_wb", ngram_range=(3, 5))
            matrix = vectorizer.fit_transform(documents)
            scores = cosine_similarity(vectorizer.transform([normalize(query)]), matrix)[0]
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
