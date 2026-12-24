import math
import re
import unicodedata
from collections import defaultdict
from datetime import timedelta
from urllib.parse import unquote, urlsplit

from .core import HORIZONS, canonical_url, identifier, instant, timestamp

BASELINE_WINDOW_DAYS = 180
BASELINE_MIN_TITLES = 20


def normalize(value):
    value = unicodedata.normalize("NFKC", value).casefold()
    return " ".join(re.findall(r"\w+", value))


def title_contains(title, phrase):
    return f" {normalize(phrase)} " in f" {normalize(title)} "


def title_matches(title, event):
    return all(title_contains(title, event[key]) for key in ("subject", "marker"))


def brier(probability, outcome):
    return round((probability - int(outcome == "yes")) ** 2, 8)


def current_evaluations(ledger, as_of=None):
    records = [item for item in ledger.records("evaluations")
               if as_of is None or instant(item["checked_at"]) <= as_of]
    replaced = {item["supersedes"] for item in records}
    return {(item["forecast_id"], item["horizon_days"]): item
            for item in records if item["id"] not in replaced}


def event_daily_rate(ledger, event, as_of):
    """How many new titles a day are expected to name the event's subject and carry its marker, or
    None while too few titles are known: how often the subject turns up, times the share of the
    source's titles with the marker.

    The ledger stores no titles, so the subject is looked up in the page address, whose words follow
    the title on most sources. It counts at least once, because a forecast subject is always copied
    from a title the source has printed. Only observations recorded since marker capture began (they
    have a "markers" field) count for the marker share, so older ones do not read as marker-free."""
    start = as_of - timedelta(days=BASELINE_WINDOW_DAYS)
    first, named, marked = as_of, set(), {}
    for item in ledger.records("observations"):
        if item["source_id"] != event["source_id"] or instant(item["observed_at"]) > as_of:
            continue
        when = instant(item.get("published_from") or item["observed_at"])
        if not start <= when <= as_of:
            continue
        first, url = min(first, when), item["url"]
        if title_contains(unquote(urlsplit(url).path), event["subject"]):
            named.add(url)
        if "markers" in item:
            marked[url] = marked.get(url, False) or event["marker"] in item["markers"]
    if len(marked) < BASELINE_MIN_TITLES:
        return None
    days = max(1, (as_of - first).total_seconds() / 86400)
    return max(1, len(named)) / days * (1 + sum(marked.values())) / (2 + len(marked))


def baselines(ledger, topic, event, as_of):
    """Per horizon, how likely the forecast event is by chance: 1 - exp(-rate * days) from the
    event's daily rate. Without enough titles it falls back to the topic's own Laplace-smoothed rate
    of resolved "yes" outcomes, which with no history is 0.5. The analysis and the publication both
    call this function, so the published baseline follows the same formula as the proposed one."""
    rate = event_daily_rate(ledger, event, as_of)
    if rate is not None:
        return {str(day): round(1 - math.exp(-rate * day), 8) for day in HORIZONS}
    topics = {item["id"]: item["topic"] for item in ledger.records("forecasts")}
    result = {}
    for horizon in HORIZONS:
        scored = [item["outcome"] for (key, day), item in current_evaluations(ledger, as_of).items()
                  if topics.get(key) == topic and day == horizon and item["outcome"] in {"yes", "no"}]
        result[str(horizon)] = round((1 + scored.count("yes")) / (2 + len(scored)), 8)
    return result


def resolution_decisions(raw, forecasts, settings, now):
    sources = {source["id"]: source for source in settings["sources"]}
    decisions = {}
    for entry in raw:
        target = entry["forecast_id"]
        if target not in forecasts:
            raise ValueError(f"Review refers to an unknown forecast: {target}")
        forecast = forecasts[target]
        day = entry["horizon_days"]
        if type(day) is not int or day not in HORIZONS:
            raise ValueError(f"Invalid review horizon: {target}")
        deadline = instant(forecast["deadlines"][str(day)])
        issued = instant(forecast["issued_at"])
        if not entry.get("reason", "").strip():
            raise ValueError(f"Decision requires a reason: {target}")
        if entry["outcome"] == "void":
            # A void retires a malformed forecast (for example a subject the source could never
            # print) from scoring. It needs only a reason, no evidence and no elapsed deadline.
            urls = []
        else:
            if deadline > now:
                raise ValueError(f"Decision requires an elapsed deadline: {target}")
            hosts = forecast.get("resolution_hosts") or sources[forecast["event"]["source_id"]]["hosts"]
            if not isinstance(entry.get("evidence_urls"), list) or not entry["evidence_urls"]:
                raise ValueError(f"Decision requires official evidence links: {target}")
            urls = list(dict.fromkeys(canonical_url(url, hosts) for url in entry["evidence_urls"]))
            if entry["outcome"] == "yes":
                if not issued < instant(entry["event_at"]) <= deadline:
                    raise ValueError(f"Decision event is outside the forecast window: {target}")
            elif entry["outcome"] == "no":
                start, end = instant(entry["coverage_from"]), instant(entry["coverage_through"])
                if not start <= issued < deadline <= end <= now:
                    raise ValueError(f"Decision does not cover the full window: {target}")
            else:
                raise ValueError(f"Invalid decision outcome: {target}")
        key = (target, day)
        previous = decisions.get(key)
        if entry.get("supersedes") != (previous["id"] if previous else None):
            raise ValueError(f"Decision must name the decision it replaces: {target}")
        decisions[key] = {**entry, "id": identifier(entry), "evidence_urls": urls}
    for key in forecasts:
        outcomes = [decisions[(key, day)]["outcome"] for day in HORIZONS if (key, day) in decisions]
        if outcomes != sorted(outcomes):
            raise ValueError(f"Decisions are inconsistent across horizons: {key}")
    return decisions


def window_covered(ledger, source_id, issued, deadline):
    """True when successful collections observed the source continuously from before `issued`
    to after `deadline`: consecutive published-time spans overlap, so no dated item could fall
    off the feed unseen. Undated feeds report no span and so never close a forecast this way."""
    spans = []
    for collection in ledger.records("collections"):
        span = (collection.get("coverage") or {}).get(source_id)
        if span and span.get("ok") and span.get("from") and span.get("through"):
            spans.append((instant(span["from"]), instant(span["through"])))
    start = reach = None
    for low, high in sorted(spans):
        if reach is None or low > reach:
            start, reach = low, high
        else:
            reach = max(reach, high)
        if start <= issued and deadline <= reach:
            return True
    return False


def capture_matches(ledger, entries, forecasts, now, resolve_government=None):
    checks_left = 8
    cached = {}
    for forecast in forecasts:
        event = forecast["event"]
        issued = instant(forecast["issued_at"])
        final_deadline = instant(forecast["deadlines"]["20"])
        for entry in entries.values():
            hosts = forecast.get("resolution_hosts")
            if (entry["source_id"] != event["source_id"]
                    or (hosts and urlsplit(entry["url"]).hostname not in hosts)
                    or not title_matches(entry["title"], event)):
                continue
            proof_id = identifier([forecast["id"], entry["id"]])
            if ledger.get("matches", proof_id) or not ledger.get("observations", entry["id"]):
                continue
            first, last, verification = entry["published_from"], entry["published_through"], None
            if not first and resolve_government and urlsplit(entry["url"]).hostname == "www.gov.uk":
                if entry["id"] not in cached and checks_left:
                    checks_left -= 1
                    cached[entry["id"]] = resolve_government(entry)
                if cached.get(entry["id"]):
                    first, last, verification = cached[entry["id"]]
            if first and issued < instant(first) and instant(last) <= min(now, final_deadline):
                ledger.put("matches", proof_id, {
                    "forecast_id": forecast["id"], "observation": entry["id"],
                    "urls": [entry["url"], verification] if verification else [entry["url"]],
                    "published_from": first, "published_through": last,
                })


def evaluate(ledger, entries, source_status, settings, raw_decisions, now, resolve_government=None):
    forecasts = {item["id"]: item for item in ledger.records("forecasts")}
    previous = current_evaluations(ledger)
    decisions = resolution_decisions(raw_decisions, forecasts, settings, now)
    capture_matches(ledger, entries, forecasts.values(), now, resolve_government)
    proof_index = defaultdict(list)
    for item in sorted(ledger.records("matches"), key=lambda record: (record["published_through"], record["id"])):
        proof_index[item["forecast_id"]].append(item)
    for key, forecast in sorted(forecasts.items()):
        source_id = forecast["event"]["source_id"]
        proofs = proof_index[key]
        for day in HORIZONS:
            deadline = instant(forecast["deadlines"][str(day)])
            if now < deadline:
                continue
            prior = previous.get((key, day))
            decision = decisions.get((key, day))
            proof = next((entry for entry in proofs if instant(entry["published_through"]) <= deadline), None)
            earlier_yes = next((decisions[(key, earlier)] for earlier in HORIZONS if earlier < day
                                and (key, earlier) in decisions
                                and decisions[(key, earlier)]["outcome"] == "yes"), None)
            later_no = next((decisions[(key, later)] for later in HORIZONS if later > day
                             and (key, later) in decisions
                             and decisions[(key, later)]["outcome"] == "no"), None)
            decision = decision or earlier_yes or later_no
            if decision:
                outcome = decision["outcome"]
                evidence = {"decision": decision["id"], "urls": decision["evidence_urls"]}
                if outcome == "yes":
                    evidence["event_at"] = decision["event_at"]
            elif proof:
                outcome = "yes"
                evidence = {field: proof[field] for field in
                            ("observation", "urls", "published_from", "published_through")}
            elif window_covered(ledger, source_id, instant(forecast["issued_at"]), deadline):
                # The window was observed without a gap and the title never matched, so the
                # event did not happen: the forecast closes as "no" without a human decision.
                outcome = "no"
                evidence = {"reason": "covered_no_match", "urls": []}
            else:
                if not source_status and prior:
                    continue
                outcome = "unknown"
                available = source_status.get(source_id, {}).get("state") == "ok"
                evidence = {"reason": "insufficient_evidence" if available else "source_unavailable",
                            "urls": []}
            if prior and prior["outcome"] == outcome and prior["evidence"] == evidence:
                continue
            probability = forecast["probabilities"][str(day)]
            reference = forecast["baseline"][str(day)]
            record = {"forecast_id": key, "horizon_days": day, "outcome": outcome, "evidence": evidence,
                      "checked_at": timestamp(now), "deadline": timestamp(deadline),
                      "supersedes": prior["id"] if prior else None,
                      "brier": brier(probability, outcome) if outcome in {"yes", "no"} else None,
                      "baseline_brier": brier(reference, outcome) if outcome in {"yes", "no"} else None}
            ledger.put("evaluations", identifier(record), record)


def scorecard(ledger):
    groups = defaultdict(list)
    forecasts = {item["id"]: item["topic"] for item in ledger.records("forecasts")}
    for (key, day), record in current_evaluations(ledger).items():
        if record["outcome"] != "void":
            groups[(forecasts[key], day)].append(record)
    result = {}
    for (topic, day), records in sorted(groups.items()):
        scored = [record for record in records if record["brier"] is not None]
        count = len(scored)
        result[(topic, day)] = {
            "scored": count, "due_checked": len(records),
            "brier": round(sum(entry["brier"] for entry in scored) / count, 4) if count else None,
            "baseline": round(sum(entry["baseline_brier"] for entry in scored) / count, 4) if count else None,
        }
    return result


def version_scorecard(ledger):
    """The per-topic scorecard mixes forecasts from different models, prompt versions and rules
    versions. This breaks the scored cases down along those axes, so a change in any of them does
    not hide inside one average. The baseline formula itself changed with rules version 4."""
    forecasts = {item["id"]: item for item in ledger.records("forecasts")}
    groups = defaultdict(list)
    for (key, day), record in current_evaluations(ledger).items():
        forecast = forecasts.get(key)
        if forecast is None or record["outcome"] == "void" or record["brier"] is None:
            continue
        groups[(forecast.get("model", "?"), forecast.get("prompt_version", "?"),
                forecast.get("rules_version", "?"))].append(record)
    result = {}
    for versions, records in sorted(groups.items()):
        count = len(records)
        result[versions] = {
            "scored": count,
            "brier": round(sum(entry["brier"] for entry in records) / count, 4),
            "baseline": round(sum(entry["baseline_brier"] for entry in records) / count, 4),
        }
    return result
