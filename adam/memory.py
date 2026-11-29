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


def recall(ledger, forecast, as_of):
    event = forecast["event"]
    query = terms(event["subject"])
    topic, source_id = forecast["topic"], event["source_id"]
    cited = set(forecast["evidence_ids"])
    candidates = []
    for item in ledger.records("observations"):
        if item["topic"] != topic or item["id"] in cited or not item["published_through"]:
            continue
        known = max(instant(item["observed_at"]), instant(item["published_through"]))
        if known >= as_of:
            continue
        match = len(terms(unquote(urlsplit(item["url"]).path)) & query)
        same_source = item["source_id"] == source_id
        if match or same_source:
            entry = {"kind": "observation", "observation_id": item["id"], "known_at": timestamp(known),
                     "source_id": item["source_id"], "official_url": item["url"],
                     "published_through": item["published_through"]}
            candidates.append(((match, same_source, known, item["id"]), entry))

    history = {item["id"]: item for item in ledger.records("forecasts")
               if item["topic"] == topic and item["id"] != forecast["id"]
               and instant(item["issued_at"]) < as_of}
    for (key, day), item in current_evaluations(ledger, as_of - timedelta(microseconds=1)).items():
        checked = instant(item["checked_at"])
        if key not in history or item["outcome"] not in {"yes", "no"}:
            continue
        earlier = history[key]
        match = len(query & terms(earlier["event"]["subject"]))
        same_source = earlier["event"]["source_id"] == source_id
        if match or same_source:
            entry = {"kind": "verified_outcome", "evaluation_id": item["id"], "known_at": item["checked_at"],
                     "forecast_id": key, "event": earlier["event"], "horizon_days": day,
                     "supersedes_evaluation_id": item["supersedes"], "outcome": item["outcome"],
                     "issued_probability": earlier["probabilities"][str(day)], "brier": item["brier"],
                     "official_evidence": item["evidence"]}
            candidates.append(((match, same_source, checked, item["id"]), entry))

    selected = []
    for _, entry in sorted(candidates, key=lambda candidate: candidate[0], reverse=True):
        if len(stable_json([*selected, entry]).encode("utf-8")) <= MAX_BYTES:
            selected.append(entry)
        if len(selected) == MAX_ENTRIES:
            break
    return selected
