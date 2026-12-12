"""Read-only health report for ADAM.

The observer only reads a checked-out ledger and run history. It never writes to the
ledger, never calls a model, and nothing in the pipeline imports it, so it cannot
influence what ADAM learns. Run it with:

    python -m adam.observer --state LEDGER_DIR [--runs runs.json] [--failures log.txt]
"""
import argparse
import json
import re
import sys
from collections import Counter, defaultdict
from datetime import UTC, date, datetime, timedelta
from html import escape
from pathlib import Path

from . import signals
from .core import HORIZONS, ROOT, TOPICS, instant, read_json

PENDING = re.compile(r"Analysis pending for (\d{4}-\d{2}-\d{2})-(\w+): (.+?)\s*$")
REVIEW_PENDING = re.compile(r"Hibaanalízis pótlásra vár: (.+?)\s*$")
HEX_ID = re.compile(r"[0-9a-f]{32}")


def load(state, kind):
    records = []
    for path in sorted((Path(state) / "records" / kind).glob("*.json")):
        try:
            records.append(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            continue
    return records


def reason_code(text):
    text = text.strip()
    detail = text[text.index("(") + 1:].split()[0].strip(":,)") if "(" in text else ""
    if text.startswith("Model text failed publication rules"):
        return f"publication_rules:{detail}" if detail else "publication_rules"
    if text.startswith("Unknown or missing evidence"):
        return "evidence_ids:empty" if detail == "empty" else "evidence_ids:unknown"
    return text[:60]


def parse_failures(log_text):
    """Count distinct (slot, topic, reason) failures and every attempt from workflow logs."""
    attempts = []
    for line in log_text.splitlines():
        match = PENDING.search(line)
        if match and match.group(2) in TOPICS:
            attempts.append((match.group(1), match.group(2), reason_code(match.group(3))))
        elif REVIEW_PENDING.search(line):
            attempts.append(("review", "review", reason_code(REVIEW_PENDING.search(line).group(1))))
    return attempts


def summarize_runs(runs, start):
    window = [run for run in runs if instant(run["createdAt"].replace("Z", "+00:00")) >= start]
    return {
        "total": len(window),
        "success": sum(run.get("conclusion") == "success" for run in window),
        "failed": sum(run.get("conclusion") in {"failure", "timed_out"} for run in window),
        "by_event": dict(Counter(run.get("event", "?") for run in window)),
    }


def current_evaluations(records):
    replaced = {item.get("supersedes") for item in records}
    return {(item["forecast_id"], item["horizon_days"]): item
            for item in records if item["id"] not in replaced}


def forecast_outcome(status):
    return "issued" if HEX_ID.fullmatch(status or "") else (status or "unknown")


def summarize(state, runs, failure_text, now, days, minimum_cases, cadence=None, lab=None, keno=None, arxiv=None):
    start = now - timedelta(days=days)
    analyses = load(state, "analyses")
    forecasts = load(state, "forecasts")
    collections = load(state, "collections")
    observations = load(state, "observations")
    recent = [item for item in analyses if instant(item["analyzed_at"]) >= start]
    slots = sorted({item["id"] for item in collections if item["id"] >= start.date().isoformat()})
    expected = len(slots) * len(TOPICS)
    done = {(item["slot"], item["topic"]) for item in analyses if item["slot"] in slots}

    topics = {}
    for topic in TOPICS:
        rows = [item for item in recent if item["topic"] == topic]
        topics[topic] = {
            "analyses": len(rows),
            "funnel": dict(Counter(forecast_outcome(item["forecast_status"]) for item in rows)),
            "forecasts": sum(item["topic"] == topic and instant(item["issued_at"]) >= start
                             for item in forecasts),
        }

    topic_of = {item["id"]: item["topic"] for item in forecasts}
    all_evaluations = [item for item in current_evaluations(load(state, "evaluations"))
                       .values() if item["forecast_id"] in topic_of]
    # Voided forecasts stay visible in the readable section but are left out of the scores.
    evaluations = [item for item in all_evaluations if item["outcome"] != "void"]
    outcomes = Counter(item["outcome"] for item in evaluations)
    unknown_reasons = Counter(item["evidence"].get("reason", "?")
                              for item in evaluations if item["outcome"] == "unknown")
    groups = defaultdict(list)
    for item in evaluations:
        groups[(topic_of[item["forecast_id"]], item["horizon_days"])].append(item)
    scorecard = []
    for topic in TOPICS:
        for day in HORIZONS:
            rows = groups.get((topic, day), [])
            scored = [item for item in rows if item["brier"] is not None]
            scorecard.append({
                "topic": topic, "horizon": day, "due": len(rows), "scored": len(scored),
                "brier": round(sum(item["brier"] for item in scored) / len(scored), 4) if scored else None,
                "baseline": round(sum(item["baseline_brier"] for item in scored) / len(scored), 4)
                if scored else None,
            })

    last_seen, newest_publication = {}, {}
    for item in observations:
        source = item["source_id"]
        last_seen[source] = max(last_seen.get(source, item["observed_at"]), item["observed_at"])
        if item.get("published_through"):
            newest_publication[source] = max(newest_publication.get(source, ""), item["published_through"])
    error_days = Counter()
    for item in collections:
        if item["id"] in slots:
            for source, status in item.get("source_status", {}).items():
                error_days[source] += status.get("state") == "error"
    sources = []
    for source in sorted(last_seen):
        newest = newest_publication.get(source)
        sources.append({
            "source": source, "observations": sum(item["source_id"] == source for item in observations),
            "newest_publication": newest[:10] if newest else None,
            "days_since_publication": (now - instant(newest)).days if newest else None,
            "error_days": error_days[source],
        })

    attempts = parse_failures(failure_text)
    distinct = {(slot, topic, reason) for slot, topic, reason in attempts}
    records_dir = Path(state) / "records"
    sizes = {kind.name: len(list(kind.glob("*.json"))) for kind in sorted(records_dir.iterdir())
             if kind.is_dir()} if records_dir.is_dir() else {}
    total_bytes = sum(path.stat().st_size for path in records_dir.rglob("*.json")) if records_dir.is_dir() else 0

    # How fast scored cases actually accrue, not how fast forecasts are issued: most issued
    # forecasts never reach a Brier score, so the issue rate badly overstates the throughput.
    scored_in_window = Counter(topic_of[item["forecast_id"]] for item in evaluations
                               if item["brier"] is not None and item.get("checked_at")
                               and instant(item["checked_at"]) >= start)
    rate = {topic: scored_in_window[topic] / days for topic in TOPICS}
    best = {topic: max((row["scored"] for row in scorecard if row["topic"] == topic), default=0)
            for topic in TOPICS}
    outlook = {topic: (None if rate[topic] == 0 else max(0, round((minimum_cases - best[topic]) / rate[topic])))
               for topic in TOPICS}

    summary = {
        "window_days": days, "generated_at": now.isoformat(timespec="seconds"),
        "runs": summarize_runs(runs, start) if runs else None,
        "completeness": {"expected": expected, "done": len(done), "slots": slots},
        "topics": topics, "outcomes": dict(outcomes), "unknown_reasons": dict(unknown_reasons),
        "scorecard": scorecard,
        "failures": {"attempts": len(attempts), "distinct": len(distinct),
                     "by_reason": dict(Counter(reason for _, _, reason in distinct)),
                     "by_topic": dict(Counter(topic for _, topic, _ in distinct))},
        "models": dict(Counter(f"{item['model_provider']}/{item['model']}" for item in recent)),
        "sources": sources, "ledger": {"records": sizes, "bytes": total_bytes},
        "outlook": {"minimum_cases": minimum_cases, "best_scored": best, "days_to_minimum": outlook},
    }
    try:
        summary["shadow"] = signals.summarize(signals.walk_forward(forecasts, evaluations))
    except (KeyError, TypeError, ValueError):
        summary["shadow"] = None
    checked = [item for item in recent + [row for row in forecasts if instant(row["issued_at"]) >= start]
               if isinstance(item.get("claim_check"), dict)]
    flagged = [item for item in checked if item["claim_check"].get("unsupported_count")
               or item["claim_check"].get("unknown_ids")]
    summary["claims"] = {
        "records": len(checked), "flagged": len(flagged),
        "unsupported": sum(item["claim_check"].get("unsupported_count", 0) for item in checked),
        "unknown_ids": sum(item["claim_check"].get("unknown_ids", 0) for item in checked),
        "tokens": dict(Counter(token for item in flagged
                               for token in item["claim_check"].get("unsupported", [])).most_common(8)),
        "by_model": dict(Counter(f"{item.get('model_provider')}/{item.get('model')}" for item in flagged)),
    }
    try:
        summary["content"] = readable(recent, forecasts, all_evaluations, now, start)
    except (KeyError, TypeError, ValueError):
        summary["content"] = None
    try:
        summary["weather"] = weather_summary(lab, now) if lab else None
    except (KeyError, TypeError, ValueError):
        summary["weather"] = None
    try:
        summary["usage"] = usage_summary(state, keno, start, days, load_prices())
    except (KeyError, TypeError, ValueError):
        summary["usage"] = None
    try:
        summary["arxiv"] = arxiv_summary(arxiv) if arxiv else None
    except (KeyError, TypeError, ValueError):
        summary["arxiv"] = None
    try:
        summary["keno"] = keno_summary(keno) if keno else None
    except (KeyError, TypeError, ValueError):
        summary["keno"] = None
    summary["cadence"] = cadence if isinstance(cadence, dict) and cadence.get("sources") is not None else None
    summary["flags"] = flags(summary)
    return summary


def flags(summary):
    found = []
    runs = summary["runs"]
    if runs and runs["total"] and runs["success"] / runs["total"] < 0.95:
        found.append(f"A futások csak {runs['success']}/{runs['total']} arányban sikeresek.")
    complete = summary["completeness"]
    if complete["expected"] and complete["done"] / complete["expected"] < 0.9:
        found.append(f"Az elemzések {complete['done']}/{complete['expected']} része készült el.")
    blocked = [reason for reason in summary["failures"]["by_reason"]
               if reason.startswith("http_4") or reason == "missing_api_key"]
    if blocked:
        found.append("Szolgáltatói hibakód vagy hiányzó kulcs a naplóban: " + ", ".join(sorted(blocked)) + ".")
    due = sum(summary["outcomes"].values())
    if due and summary["outcomes"].get("unknown", 0) / due > 0.5:
        found.append("Az esedékes értékelések több mint fele `unknown`, a pontozás ezért még kevés.")
    if not sum(item["forecasts"] for item in summary["topics"].values()):
        found.append("Az időszakban nem készült előrejelzés.")
    for item in summary["sources"]:
        if item["error_days"]:
            found.append(f"A(z) {item['source']} forrás {item['error_days']} napon hibás volt.")
        elif item["days_since_publication"] is not None and item["days_since_publication"] > 14:
            found.append(f"A(z) {item['source']} forrásban {item['days_since_publication']} napja nincs új közlés.")
    shadow = (summary.get("shadow") or {}).get("overall", {})
    if shadow.get("n", 0) >= signals.MIN_CASES and shadow.get("interval"):
        low, high = shadow["interval"]
        if low > 0:
            found.append("A modell Brier-pontszáma szignifikánsan rosszabb a determinisztikus referenciánál "
                         f"(különbség {shadow['model_minus_reference']}, 95%: {low}…{high}).")
        elif high < 0:
            found.append("A modell Brier-pontszáma szignifikánsan jobb a determinisztikus referenciánál "
                         f"(különbség {shadow['model_minus_reference']}, 95%: {low}…{high}).")
    for item in (summary.get("cadence") or {}).get("sources", []):
        if item.get("silent"):
            found.append(f"A(z) {item['source']} forrás {item['days_since_last']} napja csendes, a megfigyelt "
                         f"leghosszabb szünete {item['longest_gap_days']} nap volt.")
    claims = summary.get("claims") or {}
    if claims.get("records", 0) >= 10 and claims["flagged"] / claims["records"] > 0.2:
        found.append(f"A számellenőrző a szövegek {claims['flagged']}/{claims['records']} részénél talált "
                     "a bemenetben nem szereplő számot vagy azonosítót.")
    minimum = summary["outlook"]["minimum_cases"]
    if max(summary["outlook"]["best_scored"].values(), default=0) < minimum:
        found.append(f"Egyetlen téma-időtáv csoport sem érte el a tanuláshoz szükséges {minimum} pontozott esetet.")
    return found


def percent(part, whole):
    return f"{part / whole:.0%}" if whole else "–"


ANALYSES_PER_TOPIC = 2
FORECASTS_SHOWN = 10
ISSUE_LIMIT = 60_000  # GitHub allows 65536 characters in an issue body
OUTCOME_WORDS = {"yes": "igen", "no": "nem", "unknown": "ismeretlen", "void": "érvénytelen"}


def short_ids(text):
    """Long hex identifiers make prose unreadable; show the first eight characters."""
    return re.sub(r"\b[0-9a-f]{32}\b", lambda match: f"#{match.group(0)[:8]}", text)


def neutral(text):
    """Model-written text goes into a public GitHub issue, so render it inert: HTML escaped,
    Markdown control characters defused, and @mentions or bare www. links defanged with a
    zero-width space, so a hostile feed title cannot ping people or plant a clickable link."""
    text = escape(short_ids(text), quote=False)
    for character in ("\\", "`", "*", "_", "[", "]", "|"):
        text = text.replace(character, "\\" + character)
    text = text.replace("@", "@​").replace("www.", "www.​")
    return " ".join(text.split())


def readable(recent, forecasts, evaluations, now, start):
    """What the model concluded and forecast, assembled by code from the ledger records."""
    analyses = {topic: [] for topic in TOPICS}
    quiet = 0
    for item in sorted(recent, key=lambda row: (row["slot"], row["analyzed_at"]), reverse=True):
        if item.get("forecast_status") == "no_new_evidence" or item["topic"] not in analyses:
            quiet += item.get("forecast_status") == "no_new_evidence"
            continue
        analyses[item["topic"]].append({
            "slot": item["slot"], "model": str(item.get("model", "")).split("/")[-1],
            "status": forecast_outcome(item.get("forecast_status")),
            "conclusion": item.get("conclusion", ""), "uncertainty": item.get("uncertainty", ""),
            "abstain_reason": item.get("abstain_reason", "")})
    scored = {(item["forecast_id"], item["horizon_days"]): item for item in evaluations}
    shown = []
    for item in sorted(forecasts, key=lambda row: row["issued_at"], reverse=True):
        rows, open_horizons = [], 0
        for day in HORIZONS:
            deadline = instant(item["deadlines"][str(day)])
            result = scored.get((item["id"], day))
            if result:
                outcome = OUTCOME_WORDS.get(result["outcome"], result["outcome"])
                if result.get("brier") is not None:
                    outcome += f" (Brier {result['brier']:.3f})"
            elif deadline > now:
                outcome = f"nyitott, {max(0, (deadline - now).days)} nap van hátra"
                open_horizons += 1
            else:
                outcome = "lezárásra vár"
                open_horizons += 1
            rows.append({"horizon": day, "probability": item["probabilities"][str(day)],
                         "deadline": deadline.date().isoformat(), "outcome": outcome})
        if instant(item["issued_at"]) >= start or open_horizons:
            event = item["event"]
            shown.append({
                "topic": item["topic"], "issued": item["issued_at"][:10], "source": event["source_id"],
                "subject": event["subject"], "marker": event["marker"], "rows": rows,
                "rationale": item.get("rationale", ""), "counterargument": item.get("counterargument", ""),
                "critic": item.get("critic", ""), "model": str(item.get("model", "")).split("/")[-1]})
    return {"analyses": analyses, "quiet_analyses": quiet, "forecasts": shown}


def load_prices(path=ROOT / "config" / "prices.json"):
    try:
        return read_json(path)["models"]
    except (OSError, ValueError, KeyError, TypeError):
        return {}


def call_cost(call, price):
    """USD of one call: what the provider reported, else the list price, else unknown (None)."""
    if call.get("provider_cost_usd"):
        return call["provider_cost_usd"]
    if not price:
        return None
    cached, written = call.get("cached_tokens", 0), call.get("cache_write_tokens", 0)
    fresh = max(0, call.get("prompt_tokens", 0) - cached - written)
    return (fresh * price["input"] + cached * price["cached_input"] + written * price["cache_write"]
            + call.get("completion_tokens", 0) * price["output"]) / 1_000_000


def usage_summary(state, keno_state, start, days, prices):
    """Token use and estimated cost in the window, from the news usage records and the Keno forecasts."""
    calls = []
    for record in load(state, "usage"):
        if instant(record["at"]) >= start:
            calls += [{"area": "hírek", "model": f"{record['provider']}/{record['model']}", **call}
                      for call in record["calls"]]
    for item in load(keno_state, "keno-forecasts") if keno_state else []:
        usage, identity = item.get("usage"), item.get("model") or {}
        if usage and instant(item["generated_at"]) >= start:
            details = usage.get("prompt_tokens_details") or {}
            calls.append({"area": "Kenó", "model": f"{identity.get('provider')}/{identity.get('model')}",
                          "role": "keno", "prompt_tokens": usage.get("prompt_tokens", 0),
                          "completion_tokens": usage.get("completion_tokens", 0),
                          "cached_tokens": details.get("cached_tokens", 0),
                          "cache_write_tokens": details.get("cache_write_tokens", 0),
                          "provider_cost_usd": usage.get("cost")})
    if not calls:
        return None
    rows = {}
    for call in calls:
        row = rows.setdefault((call["area"], call["model"]),
                              {"calls": 0, "input": 0, "output": 0, "cost": 0.0, "unpriced": 0})
        row["calls"] += 1
        row["input"] += call.get("prompt_tokens", 0)
        row["output"] += call.get("completion_tokens", 0)
        cost = call_cost(call, prices.get(call["model"]))
        if cost is None:
            row["unpriced"] += 1
        else:
            row["cost"] += cost
    table = [{"area": area, "model": name, **row} for (area, name), row in sorted(rows.items())]
    total = sum(row["cost"] for row in table)
    return {"rows": table, "total_usd": round(total, 6), "unpriced_calls": sum(row["unpriced"] for row in table),
            "monthly_usd": round(total / days * 30, 4), "roles": dict(Counter(call["role"] for call in calls))}


def render_usage(usage):
    lines = ["## Tokenhasználat és becsült költség", "",
             "| Terület | Modell | Hívás | Bemeneti token | Kimeneti token | Becsült USD |",
             "| --- | --- | --- | --- | --- | --- |"]
    for row in usage["rows"]:
        cost = f"{row['cost']:.4f}" if row["calls"] > row["unpriced"] else "–"
        lines.append(f"| {row['area']} | `{row['model']}` | {row['calls']} | {row['input']} | {row['output']} | {cost} |")
    lines += ["", f"- Az időszak becsült költsége: **{usage['total_usd']:.4f} USD**, ebből a havi ütem kb. "
                  f"**{usage['monthly_usd']:.2f} USD**.",
              "- Hívások szerepkörönként: " + ", ".join(f"{name} {count}" for name, count in sorted(usage["roles"].items()))]
    if usage["unpriced_calls"]:
        lines.append(f"- {usage['unpriced_calls']} hívásnak nincs listaára (például ingyenes szint), ezek nincsenek beárazva.")
    lines += ["- Csak a hírelemzés és a Kenó hívásai szerepelnek. A nyelvi mérés, a próbák és a kísérletek hívásai "
              "nem, a pontos számlát a szolgáltató oldalán látod.", ""]
    return lines


ARCHIVE_DELAY_DAYS = 5  # the ERA5 data the lab resolves against appears about five days late


def weather_summary(lab_state, now):
    """The weather lab as seen from its own records. It only reads files and imports nothing from the lab."""
    questions = load(lab_state, "weather-questions")
    if not questions:
        return None
    outcomes = {item["id"]: item for item in load(lab_state, "weather-resolutions")}
    pending = [item for item in questions if item["id"] not in outcomes]
    latest_day = max(item["issued_on"] for item in questions)
    latest = sorted((item for item in questions if item["issued_on"] == latest_day),
                    key=lambda item: (item["horizon"], item["variable"], item["threshold"]))
    scored = defaultdict(lambda: {"n": 0, "paired": 0, "climatology": 0.0, "paired_climatology": 0.0,
                                  "nwp": 0.0, "days": set(), "offset_sum": 0.0, "offset_n": 0})
    for item in questions:
        result = outcomes.get(item["id"])
        if not result:
            continue
        row = scored[(item["variable"], item["horizon"])]
        row["n"] += 1
        row["days"].add(item["target_date"])
        row["climatology"] += (item["climatology_probability"] - result["outcome"]) ** 2
        # Each day carries several thresholds on one measurement, so the mean forecast-minus-measured
        # offset (°C, for the temperature questions) is the honest signal, not the question count.
        if item["variable"] == "tmax" and item.get("nwp") and result.get("observed_tmax") is not None:
            row["offset_sum"] += item["nwp"]["value"] - result["observed_tmax"]
            row["offset_n"] += 1
        if item.get("nwp"):
            row["paired"] += 1
            row["paired_climatology"] += (item["climatology_probability"] - result["outcome"]) ** 2
            row["nwp"] += (item["nwp"]["probability"] - result["outcome"]) ** 2
    table = []
    for (variable, horizon), row in sorted(scored.items()):
        table.append({
            "variable": variable, "horizon": horizon, "resolved": row["n"], "days": len(row["days"]),
            "offset": round(row["offset_sum"] / row["offset_n"], 1) if row["offset_n"] else None,
            "climatology": round(row["climatology"] / row["n"], 4),
            "nwp": round(row["nwp"] / row["paired"], 4) if row["paired"] else None,
            "skill": round(1 - row["nwp"] / row["paired_climatology"], 3)
            if row["paired"] and row["paired_climatology"] else None})
    next_due = min((date.fromisoformat(item["target_date"]) for item in pending), default=None)
    resolved_days = len({item["target_date"] for item in questions if item["id"] in outcomes})
    return {
        "issued": len(questions), "resolved": len(outcomes), "pending": len(pending),
        "resolved_days": resolved_days,
        "days_issued": len({item["issued_on"] for item in questions}),
        "next_resolution": (next_due + timedelta(days=ARCHIVE_DELAY_DAYS)).isoformat() if next_due else None,
        "latest_day": latest_day, "latest": latest, "scores": table}


def render_weather(weather):
    lines = ["## Időjárás-tesztpad (Budapest, kísérleti)", "",
             f"Kiadott kérdés: {weather['issued']} ({weather['days_issued']} napon), lezárt: {weather['resolved']} "
             f"({weather['resolved_days']} független nap), függőben: {weather['pending']}"
             + (f", a következő lezárás {weather['next_resolution']} körül" if weather["next_resolution"] else "") + ".", ""]
    lines += [f"Legutóbbi kiadás ({weather['latest_day']}): a napi maximumhőmérséklet és a csapadék valószínűsége. "
              "Az NWP az ECMWF-előrejelzés, a klimatológia az 1991–2020-as átlag.", "",
              "| Céldátum | Kérdés | NWP-előrejelzés | NWP valószínűség | Klimatológia |", "| --- | --- | --- | --- | --- |"]
    for item in weather["latest"]:
        nwp = item.get("nwp")
        question = (f"napi maximum > {item['threshold']} °C" if item["variable"] == "tmax"
                    else f"csapadék ≥ {item['threshold']} mm")
        value = f"{nwp['value']} {'°C' if item['variable'] == 'tmax' else 'mm'}" if nwp else "nincs (16 napnál messzebb)"
        lines.append(f"| {item['target_date']} ({item['horizon']} nap) | {question} | {value} | "
                     f"{f'{nwp['probability']:.0%}' if nwp else '–'} | {item['climatology_probability']:.0%} |")
    lines += [""]
    if weather["scores"]:
        lines += ["| Változó | Időtáv | Lezárt (kérdés / nap) | Átlagos eltolódás | Klimatológia Brier | NWP Brier | NWP javulása |",
                  "| --- | --- | --- | ---: | --- | --- | --- |"]
        for row in weather["scores"]:
            skill = f"{row['skill']:+.1%}" if row["skill"] is not None else "–"
            offset = f"{row['offset']:+.1f} °C" if row["offset"] is not None else "–"
            lines.append(f"| {'napi maximum' if row['variable'] == 'tmax' else 'csapadék ≥ 1 mm'} | {row['horizon']} nap "
                         f"| {row['resolved']} / {row['days']} | {offset} | {row['climatology']} "
                         f"| {row['nwp'] if row['nwp'] is not None else '–'} | {skill} |")
        lines += ["", "A Brier-pontszámnál a kisebb a jobb, a javulás pozitív, ha az NWP pontosabb a klimatológiánál. "
                  "Naponta több küszöb ugyanarra a mérésre épül, ezért a független minta a napok száma, nem a kérdéseké. "
                  "Az átlagos eltolódás az előrejelzés mínusz a mért hőmérséklet (pozitív = túl meleg előrejelzés); "
                  "eltolódás-korrekció csak 20–30 független nap után indokolt. Kevés napnál a különbség még nem értelmezhető."]
    else:
        lines += ["Még nincs lezárt kérdés, az első eredmények a következő lezárás után jönnek."]
    lines += ["", "Időjárási adatok: Open-Meteo.com (CC BY 4.0), ERA5: Copernicus Climate Change Service információ.", ""]
    return lines


def render_content(content, compact=False):
    per_topic = 1 if compact else ANALYSES_PER_TOPIC
    limit = FORECASTS_SHOWN // 2 if compact else FORECASTS_SHOWN
    lines = ["## Elemzések témánként (a modell következtetései)", ""]
    written = False
    for topic, items in content["analyses"].items():
        if not items:
            continue
        written = True
        lines += [f"### {TOPICS[topic]}", ""]
        for item in items[:per_topic]:
            status = {"issued": "előrejelzés kiadva", "abstained": "tartózkodott"}.get(item["status"], item["status"])
            lines += [f"**{item['slot']}** · {item['model']} · {status}", "",
                      f"> {neutral(item['conclusion'])}", ">",
                      f"> *Bizonytalanság:* {neutral(item['uncertainty'])}", ""]
            if item.get("abstain_reason"):
                lines += [f"*Miért tartózkodott:* {neutral(item['abstain_reason'])}", ""]
        if len(items) > per_topic:
            lines += [f"({len(items) - per_topic} korábbi elemzés ebben az időszakban nem szerepel itt.)", ""]
    if not written:
        lines += ["Ebben az időszakban nem készült érdemi elemzés.", ""]
    if content["quiet_analyses"]:
        lines += [f"{content['quiet_analyses']} elemzés azt rögzítette, hogy nincs új, elemezhető megfigyelés.", ""]
    lines += ["## Előrejelzések és állásuk", ""]
    if not content["forecasts"]:
        lines += ["Ebben az időszakban nincs kiadott vagy nyitott előrejelzés.", ""]
    for item in content["forecasts"][:limit]:
        lines += [f"### {item['subject']} + `{item['marker']}` ({item['source']}, {TOPICS.get(item['topic'], item['topic'])})", "",
                  f"Kiadva: {item['issued']} · {item['model']}", "",
                  "| Időtáv | Valószínűség | Határidő | Kimenet |", "| --- | --- | --- | --- |"]
        lines += [f"| {row['horizon']} nap | {row['probability']:.0%} | {row['deadline']} | {row['outcome']} |"
                  for row in item["rows"]]
        lines += ["", f"*Indoklás:* {neutral(item['rationale'])}", "",
                  f"*Ellenérv:* {neutral(item['counterargument'])}", ""]
        if item["critic"]:
            lines += [f"*Kritikus:* {neutral(item['critic'])}", ""]
    if len(content["forecasts"]) > limit:
        lines += [f"({len(content['forecasts']) - limit} további előrejelzés nem szerepel itt.)", ""]
    return lines


def keno_summary(keno_state):
    """The Keno lab's live scores from its own records. It only reads files and imports nothing from the lab."""
    evaluations = load(keno_state, "keno-evaluations")
    replaced = {item["supersedes"] for item in evaluations if item["supersedes"]}
    live = [item for item in evaluations if item["live"] and item["id"] not in replaced]
    forecasts = {item["id"]: item for item in load(keno_state, "keno-forecasts")}
    if not forecasts:
        return None
    groups = defaultdict(list)
    for item in live:
        model = (forecasts.get(item["forecast_id"]) or {}).get("model") or {}
        name = str(model.get("model") or "–").split("/")[-1]
        groups[(item["variant"], name, item["series"])].append(item)

    def mean(rows, key):
        return sum(row[key] for row in rows) / len(rows)

    def picks(rows):
        # The model's own top-ten selections. If the model never discriminates (uniform
        # probabilities), these collapse to a single constant set, which the report should show.
        sets = [tuple((forecasts.get(row["forecast_id"]) or {}).get("top10") or ()) for row in rows]
        sets = [chosen for chosen in sets if chosen]
        if not sets:
            return {"distinct": 0, "common": None}
        return {"distinct": len(set(sets)), "common": list(Counter(sets).most_common(1)[0][0])}

    by_date = defaultdict(dict)
    for item in live:
        by_date[item["date"]][item["variant"]] = item
    paired = [(row["a"], row["b"]) for row in by_date.values() if "a" in row and "b" in row]
    return {
        "rows": [{"variant": variant, "model": name, "series": "–" if variant == "reference" else series[:8], "days": len(rows),
                  "brier": mean(rows, "brier"), "deviation": mean(rows, "deviation"),
                  "top10": mean(rows, "top10_hits"), "picks": picks(rows)}
                 for (variant, name, series), rows in sorted(groups.items())],
        "paired": len(paired),
        "b_minus_a": sum(b["brier"] - a["brier"] for a, b in paired) / len(paired) if paired else None,
        "invalid": sum(item["status"] == "invalid" for item in forecasts.values()),
        "missing": sum(item["status"] == "missing" for item in forecasts.values()),
        "last_day": max((item["date"] for item in live), default=None),
    }


def render_picks(info):
    """Show how many distinct top-ten sets the model chose and the most common one. A single
    constant set (e.g. 1–10) means the model never ranked the numbers at all."""
    if not info or not info["common"]:
        return "–"
    common = info["common"]
    span = "1–10" if common == list(range(1, 11)) else ", ".join(str(number) for number in common)
    return f"{info['distinct']}× · {span}"


def render_keno(keno):
    lines = ["", "## Kenó-labor (negatív kontroll)", "",
             ("Független húzásnál minden szám helyes becslése 25%, a várt Brier-pontszám 0,1875, a tíz "
              "legmagasabbra rangsorolt számból pedig átlagosan 2,5 talál. A cél nem a találat, hanem hogy a "
              "modell ne lásson mintát ott, ahol nincs."), ""]
    if keno["rows"]:
        lines += [f"Utolsó értékelt húzás: {keno['last_day']}.", "",
                  "| Változat | Modell | Sorozat | Lezárt nap | Brier | Eltérés 25%-tól | Top 10 találat "
                  "| Top-10 tippek (eltérő · jellemző) |",
                  "| --- | --- | --- | ---: | ---: | ---: | ---: | --- |"]
        for row in keno["rows"]:
            lines.append(f"| {row['variant']} | `{row['model']}` | `{row['series']}` | {row['days']} "
                         f"| {row['brier']:.6f} | {row['deviation']:.6f} | {row['top10']:.2f} "
                         f"| {render_picks(row['picks'])} |")
    else:
        lines.append("Még nincs lezárt élő értékelés.")
    lines.append("")
    if keno["paired"]:
        lines.append(f"- A és B közös húzásai: {keno['paired']}, B mínusz A átlagos Brier: {keno['b_minus_a']:+.6f} "
                     "(negatív érték a visszacsatolás javára szól).")
        if keno["paired"] < 30:
            lines.append("- 30 közös nap alatt az eredmény csak működési próba, nem következtetés.")
    lines.append(f"- Hibás modellválasz: {keno['invalid']}, hiányzó: {keno['missing']}.")
    return lines


def arxiv_summary(arxiv_state):
    """The research watch writes this file itself; the report only lays it out."""
    path = Path(arxiv_state) / "summary.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None


def render_arxiv(watch):
    def share(value):
        return "–" if value is None else f"{value:.1%}"

    lines = ["", "## Kutatásfigyelő (arXiv, cs.AI)", "",
             (f"Utolsó lezárt hét kezdete: {watch['last_week']}. A kéziratok nincsenek lektorálva. A hírcímek száma "
              f"az utolsó {watch['news_window_days']} napra vonatkozik ({watch['headlines']} címből; gyűjtés: "
              f"{watch['news_since']} óta)."), "",
             "| Kifejezés | arány | 4 hete | 52 hete | hírcím | trendbecslés 1 / 4 hét |",
             "| --- | ---: | ---: | ---: | ---: | ---: |"]
    for item in watch["topics"]:
        chances = " / ".join("–" if item[key] is None else f"{item[key]:.0%}" for key in ("trend_1", "trend_4"))
        lines.append(f"| {item['phrase']} | {share(item['share'])} | {share(item['share_4'])} "
                     f"| {share(item['share_52'])} | {item['headlines']} | {chances} |")
    lines += ["", "A trendbecslés annak esélye, hogy az arány az utolsó 8 hét mediánja fölött lesz."]
    for horizon, block in sorted(watch["backtest"].items()):
        lines.append(f"- Visszatesztelés {horizon} hétre ({block['cases']} eset), Brier: trend "
                     f"{block['brier']['trend']:.4f}, alapgyakoriság {block['brier']['base']:.4f}.")
    for horizon, block in sorted(watch["forward"].items()):
        lines.append(f"- Előre rögzített becslések {horizon} hétre ({block['cases']} lezárt eset), Brier: trend "
                     f"{block['brier']['trend']:.4f}, alapgyakoriság {block['brier']['base']:.4f}.")
    if not watch["forward"]:
        lines.append("- Előre rögzített becslés még nem zárult le.")
    return lines


def render(summary, compact=False):
    lines = [f"# ADAM heti riport ({summary['generated_at'][:10]}, {summary['window_days']} nap)", "",
             "Ez a riport csak olvassa a naplót és a futástörténetet. Nem ír a naplóba, nem hív modellt, "
             "és az ADAM nem olvassa vissza.", "", "## Észrevételek", ""]
    lines += [f"- {item}" for item in summary["flags"]] or ["- Nincs kiemelendő eltérés."]
    content = summary.get("content")
    if content:
        lines += [""] + render_content(content, compact)
    if summary.get("weather"):
        lines += render_weather(summary["weather"])
    if summary.get("keno"):
        lines += render_keno(summary["keno"])
    if summary.get("arxiv"):
        lines += render_arxiv(summary["arxiv"])
    if summary.get("usage"):
        lines += render_usage(summary["usage"])
    runs = summary["runs"]
    complete = summary["completeness"]
    lines += ["", "## Működés", ""]
    if runs:
        lines.append(f"- Futások: {runs['success']} sikeres / {runs['failed']} sikertelen / {runs['total']} összesen "
                     f"({percent(runs['success'], runs['total'])}) · {runs['by_event']}")
    lines.append(f"- Elkészült elemzések: {complete['done']} / {complete['expected']} "
                 f"({percent(complete['done'], complete['expected'])})")
    failures = summary["failures"]
    lines.append(f"- Elemzési hiba a naplókban: {failures['distinct']} különböző ({failures['attempts']} próbálkozás)")
    for reason, count in sorted(failures["by_reason"].items(), key=lambda row: -row[1]):
        lines.append(f"  - `{reason}`: {count}")
    lines.append("- Modellek: " + (", ".join(f"`{name}` ({count})" for name, count in summary["models"].items()) or "–"))

    lines += ["", "## Előrejelzések témánként", "", "| Téma | Elemzés | Kiadott | Kimenetek |", "| --- | --- | --- | --- |"]
    for topic, item in summary["topics"].items():
        funnel = ", ".join(f"{name} {count}" for name, count in sorted(item["funnel"].items())) or "–"
        lines.append(f"| {TOPICS[topic]} | {item['analyses']} | {item['forecasts']} | {funnel} |")

    lines += ["", "## Kiértékelés", ""]
    if summary["outcomes"]:
        lines.append("- Kimenetek: " + ", ".join(f"{name} {count}" for name, count in sorted(summary["outcomes"].items())))
        if summary["unknown_reasons"]:
            lines.append("- `unknown` okai: " + ", ".join(f"{name} {count}" for name, count in summary["unknown_reasons"].items()))
        lines += ["", "| Téma | Időtáv | Esedékes | Pontozott | Brier | Alapérték |", "| --- | --- | --- | --- | --- | --- |"]
        for row in summary["scorecard"]:
            if row["due"]:
                lines.append(f"| {TOPICS[row['topic']]} | {row['horizon']} nap | {row['due']} | {row['scored']} "
                             f"| {row['brier'] if row['brier'] is not None else '–'} "
                             f"| {row['baseline'] if row['baseline'] is not None else '–'} |")
    else:
        lines.append("Még nincs esedékes értékelés.")
    outlook = summary["outlook"]
    lines += ["", f"A tanulási kapu csoportonként {outlook['minimum_cases']} pontozott esetet kér. "
              "Becsült napok az eléréshez a mostani ütem alapján (alsó becslés):", ""]
    for topic in TOPICS:
        days = outlook["days_to_minimum"][topic]
        lines.append(f"- {TOPICS[topic]}: legjobb csoport {outlook['best_scored'][topic]} eset, "
                     f"{'nincs ütem' if days is None else f'~{days} nap'}")

    shadow = summary.get("shadow")
    if shadow and shadow["overall"]["n"]:
        lines += ["", "## Árnyék-referencia (csak riport, az ADAM nem használja)", "",
                  "A referencia forrásonkénti és időtávonkénti, a téma alapértékéhez húzott arány, "
                  "amely csak a kiadáskor már lezárt kimenetekből számol. A kevert érték a modell és a referencia "
                  "átlaga. A Brier-pontszámnál a kisebb a jobb. A különbség a modell mínusz a referencia, "
                  "a negatív érték a modell javára szól.", "",
                  "| Időtáv | Eset | Előrejelzés | Modell | Alapérték | Referencia | Kevert | Különbség (95%) |",
                  "| --- | --- | --- | --- | --- | --- | --- | --- |"]
        for label, item in (("összes", shadow["overall"]), *((f"{day} nap", shadow["by_horizon"][day])
                                                           for day in HORIZONS)):
            if item["n"]:
                interval = f" ({item['interval'][0]}…{item['interval'][1]})" if item["interval"] else ""
                lines.append(f"| {label} | {item['n']} | {item['forecasts']} | {item['model']} | {item['topic_rate']} "
                             f"| {item['reference']} | {item['blend']} | {item['model_minus_reference']}{interval} |")
        if shadow["overall"]["n"] < shadow["minimum_cases"] or not shadow["overall"]["interval"]:
            lines += ["", f"Még kevés az eset (legalább {shadow['minimum_cases']} eset és "
                      f"{signals.MIN_CLUSTERS} előrejelzés kell), ezért a különbség nem értelmezhető."]
        lines += ["", "| Modell valószínűsége | Eset | Átlagos becslés | Tényleges arány |", "| --- | --- | --- | --- |"]
        lines += [f"| {row['range']} | {row['n']} | {row['predicted'] if row['predicted'] is not None else '–'} "
                  f"| {row['observed'] if row['observed'] is not None else '–'} |" for row in shadow["reliability"]]

    claims = summary.get("claims")
    if claims and claims["records"]:
        lines += ["", "## Számellenőrző (jelez, nem utasít el)", "",
                  "A modell szövegében szereplő jelentős számokat, dátumokat és azonosítókat veti össze a modellnek "
                  "átadott bemenettel. A származtatott értékek (összeg, különbség) nem ismerhetők fel, ezért "
                  "találat nem jelent feltétlenül hibát.", "",
                  f"- Ellenőrzött szöveg: {claims['records']}, találattal: {claims['flagged']} "
                  f"({percent(claims['flagged'], claims['records'])})",
                  f"- Nem támogatott szám vagy dátum: {claims['unsupported']}, ismeretlen azonosító: {claims['unknown_ids']}"]
        if claims["tokens"]:
            lines.append("- Leggyakoribb nem támogatott értékek: " + ", ".join(
                f"`{token}` ({count})" for token, count in claims["tokens"].items()))
        if claims["by_model"]:
            lines.append("- Találatok modellenként: " + ", ".join(
                f"`{name}` ({count})" for name, count in claims["by_model"].items()))

    cadence = summary.get("cadence")
    if cadence:
        lines += ["", "## Ütemmodell a hírfolyamokra (csak riport, az ADAM nem használja)", "",
                  "A modell az élő hírfolyamok ismétlődő közléseit sorozatokba rendezi, és a megjelenések közti "
                  "időközökből becsüli, mekkora az esély a következő megjelenésre az utolsó óta eltelt idő "
                  "ismeretében. A valószínűségek kisminta miatt simítottak. A forrás akkor csendes, ha az "
                  "eddigi leghosszabb szünete másfélszeresénél is régebben nem közölt.", "",
                  "| Forrás | Dátumozott elem | Leghosszabb szünet (nap) | Utolsó óta (nap) | Állapot |",
                  "| --- | --- | --- | --- | --- |"]
        for item in cadence["sources"]:
            state = ("csendes" if item.get("silent") else "rendben") if "silent" in item else "kevés adat"
            lines.append(f"| {item['source']} | {item['dated']}/{item['items']} | {item.get('longest_gap_days', '–')} "
                         f"| {item.get('days_since_last', '–')} | {state} |")
        if cadence.get("markers"):
            lines += ["", "| Forrás | Jelölő | Sorozat | Előfordulás | Medián időköz | Utolsó óta | 3 nap | 5 nap | 10 nap | 20 nap |",
                      "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |"]
            for item in cadence["markers"]:
                chances = " | ".join(f"{item['probability'][day]:.0%}" if item["probability"][day] is not None else "–"
                                     for day in ("3", "5", "10", "20"))
                lines.append(f"| {item['source']} | {item['marker']} | {item['label']} | {item['occurrences']} "
                             f"| {item['median_gap_days']} nap | {item['days_since_last']} nap | {chances} |")
        else:
            lines += ["", "Egyik beállított jelölőhöz sem tartozik még legalább négy közlésből álló sorozat."]
        if cadence.get("backtest"):
            lines += ["", "Visszamenőleges teszt a hírfolyam saját történetén (minden közlést az előzők alapján becsül):", "",
                      "| Időtáv | Eset | Ütemmodell Brier | Állandó 50% Brier |", "| --- | --- | --- | --- |"]
            lines += [f"| {day} nap | {row['n']} | {row['model_brier']} | {row['constant_brier']} |"
                      for day, row in cadence["backtest"].items()]
            lines.append("Nagyon kevés eset, ezért csak tájékoztató.")

    lines += ["", "## Források", "", "| Forrás | Megfigyelés | Legújabb közlés | Napja | Hibás napok |", "| --- | --- | --- | --- | --- |"]
    for item in summary["sources"]:
        lines.append(f"| {item['source']} | {item['observations']} | {item['newest_publication'] or '–'} "
                     f"| {item['days_since_publication'] if item['days_since_publication'] is not None else '–'} "
                     f"| {item['error_days']} |")
    ledger = summary["ledger"]
    lines += ["", "## Napló mérete", "", f"- {sum(ledger['records'].values())} rekord, {ledger['bytes'] / 1024:.0f} KiB",
              "- " + ", ".join(f"{name} {count}" for name, count in sorted(ledger["records"].items()))]
    text = chr(10).join(lines) + chr(10)
    if len(text) > ISSUE_LIMIT and content and not compact:
        return render(summary, compact=True)  # fewer analyses and forecasts, so it still fits in an issue
    if len(text) > ISSUE_LIMIT:
        text = text[:ISSUE_LIMIT].rsplit(chr(10), 1)[0] + chr(10) + "(A riport itt le lett vágva.)" + chr(10)
    return text


def main():
    parser = argparse.ArgumentParser(description="ADAM heti, csak olvasó riport")
    parser.add_argument("--state", type=Path, required=True, help="Kiolvasott napló (a records mappa szülője)")
    parser.add_argument("--runs", type=Path, help="gh run list --json createdAt,conclusion,event kimenete")
    parser.add_argument("--failures", type=Path, help="Workflow-naplókból kigyűjtött sorok")
    parser.add_argument("--days", type=int, default=7)
    parser.add_argument("--now", type=instant)
    parser.add_argument("--min-cases", type=int, default=30)
    parser.add_argument("--cadence", type=Path, help="Az adam.cadence által írt JSON (nem kötelező)")
    parser.add_argument("--lab", type=Path, help="Az időjárás-tesztpad (lab ág) kiolvasott mappája (nem kötelező)")
    parser.add_argument("--keno", type=Path, help="A Kenó-labor (keno-lab ág) kiolvasott mappája (nem kötelező)")
    parser.add_argument("--arxiv", type=Path, help="A kutatásfigyelő (arxiv ág) kiolvasott mappája (nem kötelező)")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    runs = json.loads(args.runs.read_text(encoding="utf-8")) if args.runs else []
    failure_text = args.failures.read_text(encoding="utf-8", errors="replace") if args.failures else ""
    cadence = None
    if args.cadence and args.cadence.is_file():
        try:
            cadence = json.loads(args.cadence.read_text(encoding="utf-8"))
        except ValueError:
            cadence = None
    report = render(summarize(args.state, runs, failure_text, args.now or datetime.now(UTC),
                              args.days, args.min_cases, cadence, args.lab, args.keno, args.arxiv))
    if args.output:
        args.output.write_text(report, encoding="utf-8", newline="\n")
    else:
        sys.stdout.reconfigure(encoding="utf-8")
        print(report, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
