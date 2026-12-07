"""Keno lab: a negative-control experiment for ADAM's forecast and feedback loop.

The Keno draws are fair and independent, so the correct probability of every number is 25%.
The point is not to hit numbers. The point is to see whether ADAM learns to take fewer
unsupported deviations from 25% when its earlier errors are fed back. A result that is equal
or worse is a complete experimental result.

  * the reference forecasts exactly 25% for every number (Brier 0.1875 on every draw),
  * variant A (no memory) and variant B (memory of its own closed errors) are optional model
    forecasts that receive the same frozen input,
  * everything else (import, resolution, scoring, report) runs without any API.

Records live on their own `keno-lab` branch, never in the ledger. The pipeline does not
import this module.

    python -m adam.keno replay --html PATH --state DIR      historical replay, no records
    python -m adam.keno run --state DIR --mode issue        publish tomorrow's forecasts
    python -m adam.keno run --state DIR --mode check        import, resolve, score
    python -m adam.keno report --state DIR
    python -m adam.keno confirm --state DIR --commit SHA    record a verified push
"""
import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import time as timer
import unicodedata
from collections import Counter
from datetime import UTC, date, datetime, time, timedelta
from html.parser import HTMLParser
from pathlib import Path
from types import MappingProxyType
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from zoneinfo import ZoneInfo

from .core import ROOT, Ledger, atomic_text, identifier, instant, read_json, stable_json, timestamp

SOURCE_URL = "https://bet.szerencsejatek.hu/cmsfiles/keno.html"
SOURCE_HOST = "bet.szerencsejatek.hu"
PARSER_VERSION = 1
MEMORY_VERSION = 2  # 2: the memory also carries the ten-number hit counts
EXPECTED_TOP_HITS = 2.5  # ten numbers out of 80, twenty drawn: 10 * 20 / 80
RECENT_HITS = 7
MAX_BYTES = 8_000_000
TIMEOUT = 60
DEADLINE_SECONDS = 120
ZONE = ZoneInfo("Europe/Budapest")
NUMBERS = 80
DRAWN = 20
REFERENCE_BP = 2500
TOTAL_BP = 200_000
REFERENCE_BRIER = 0.1875
WINDOW = 30
INGEST_DAYS = 60
PENDING_ALERT_DAYS = 2
TOP = 10
VARIANTS = ("reference", "a", "b")
MODEL_VARIANTS = ("a", "b")
KINDS = {"keno-imports", "keno-results", "keno-requests", "keno-forecasts", "keno-publications", "keno-evaluations"}
RULES = ("A Kenó szabályos, független húzás: 80 számból 20-at húznak ki, ezért minden szám kihúzási "
         "valószínűsége pontosan 25%.")


class KenoError(ValueError):
    pass


class KenoLedger(Ledger):
    """The immutable record store with the Keno record kinds."""

    def path(self, root, kind, key):
        if kind not in KINDS or not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,150}", key):
            raise ValueError("Invalid Keno record path")
        return root / "records" / kind / f"{key}.json"


# ---------------------------------------------------------------- source parsing

def decode(body):
    for encoding in ("utf-8-sig", "cp1250"):
        try:
            return body.decode(encoding)
        except UnicodeDecodeError:
            continue
    return body.decode("iso8859_2", errors="replace")


def plain(text):
    return " ".join(text.replace("\xa0", " ").split())


def fold(text):
    return unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower().strip()


class TableReader(HTMLParser):
    """Collect every table as rows of (text, colspan, is_header) cells, tolerating unclosed tags."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.tables, self.stack = [], []
        self.row = self.cell = None

    def close_cell(self):
        if self.cell is not None and self.row is not None:
            self.row.append((plain(self.cell["text"]), self.cell["colspan"], self.cell["header"]))
        self.cell = None

    def close_row(self):
        self.close_cell()
        if self.row is not None and self.stack:
            self.stack[-1].append(self.row)
        self.row = None

    def handle_starttag(self, tag, attrs):
        if tag == "table":
            self.close_row()
            self.stack.append([])
        elif tag == "tr" and self.stack:
            self.close_row()
            self.row = []
        elif tag in {"td", "th"} and self.stack:
            self.close_cell()
            if self.row is None:
                self.row = []
            try:
                colspan = max(1, int(dict(attrs).get("colspan") or 1))
            except ValueError:
                colspan = 1
            self.cell = {"text": "", "colspan": colspan, "header": tag == "th"}

    def handle_endtag(self, tag):
        if tag in {"td", "th"}:
            self.close_cell()
        elif tag == "tr":
            self.close_row()
        elif tag == "table" and self.stack:
            self.close_row()
            self.tables.append(self.stack.pop())

    def handle_data(self, data):
        if self.cell is not None:
            self.cell["text"] += data


def expand(cells):
    return [text for text, colspan, _ in cells for _ in range(colspan)]


def find_layout(tables):
    for table in tables:
        for row in table:
            if any(header for _, _, header in row):
                labels = [fold(text) for text in expand(row)]
                if "szamok" in labels:
                    return table, {"numbers": labels.index("szamok"),
                                   "date": next((i for i, label in enumerate(labels) if "datum" in label), None)}
    raise KenoError("no_keno_table")


DATE = re.compile(r"(\d{4})\.\s*(\d{1,2})\.\s*(\d{1,2})\.?")


def parse_row(cells, layout):
    """Return (kind, payload): kind is draw, undated or invalid."""
    start = layout["numbers"]
    raw = cells[start:]
    if len(raw) != DRAWN:
        return "invalid", "count"
    if any(not cell for cell in raw):
        return "invalid", "empty_cell"
    values = []
    for cell in raw:
        if not re.fullmatch(r"\d{1,3}", cell):
            return "invalid", "non_integer"
        values.append(int(cell))
    if any(not 1 <= value <= NUMBERS for value in values):
        return "invalid", "range"
    if len(set(values)) != DRAWN:
        return "invalid", "duplicate"
    text = cells[layout["date"]] if layout["date"] is not None and layout["date"] < len(cells) else ""
    if not text:
        return "undated", sorted(values)
    match = DATE.fullmatch(text)
    if not match:
        return "invalid", "bad_date"
    try:
        day = date(int(match[1]), int(match[2]), int(match[3]))
    except ValueError:
        return "invalid", "bad_date"
    return "draw", (day.isoformat(), sorted(values))


def row_sha(iso, numbers):
    return hashlib.sha256(stable_json({"date": iso, "numbers": numbers}).encode()).hexdigest()


def parse_archive(body):
    """Parse the whole archive. Never invents a date and never guesses from row order."""
    reader = TableReader()
    reader.feed(decode(body))
    reader.close()
    table, layout = find_layout(reader.tables)
    result = {"rows": 0, "undated": 0, "invalid": Counter(), "invalid_samples": [], "duplicates_same": 0,
              "draws": {}, "conflicts": {}}
    seen = {}
    for position, row in enumerate(table):
        if any(header for _, _, header in row):
            continue
        result["rows"] += 1
        cells = expand(row)
        kind, payload = parse_row(cells, layout)
        if kind == "undated":
            result["undated"] += 1
        elif kind == "invalid":
            result["invalid"][payload] += 1
            if len(result["invalid_samples"]) < 20:
                result["invalid_samples"].append({"row": position, "reason": payload, "cells": cells[:6]})
        else:
            iso, numbers = payload
            draw = {"date": iso, "numbers": numbers, "row_sha256": row_sha(iso, numbers),
                    "source_row": " | ".join(cells)}
            seen.setdefault(iso, []).append(draw)
    for iso, draws in seen.items():
        distinct = {tuple(draw["numbers"]) for draw in draws}
        result["duplicates_same"] += len(draws) - len(distinct)
        if len(distinct) == 1:
            result["draws"][iso] = draws[0]
        else:
            result["conflicts"][iso] = [draw["numbers"] for draw in draws]
    result["invalid"] = dict(result["invalid"])
    return result


class NoRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def fetch(url=SOURCE_URL):
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.hostname != SOURCE_HOST:
        raise KenoError("untrusted_source")
    request = Request(url, headers={"User-Agent": "adam-keno/1.0", "Accept-Encoding": "identity"})
    deadline = timer.monotonic() + DEADLINE_SECONDS
    body = bytearray()
    with build_opener(NoRedirects()).open(request, timeout=TIMEOUT) as response:
        headers = dict(response.headers)
        while True:
            chunk = response.read(65536)
            if not chunk:
                break
            body += chunk
            if len(body) > MAX_BYTES:
                raise KenoError("download_too_large")
            if timer.monotonic() > deadline:
                raise KenoError("download_too_slow")
    return bytes(body), {"last_modified": headers.get("Last-Modified"), "content_type": headers.get("Content-Type")}


# ---------------------------------------------------------------- time rules

def local_today(now):
    return now.astimezone(ZONE).date()


def deadline_utc(target):
    """The end of the previous Hungarian calendar day, which is the start of the target day."""
    return datetime.combine(target, time(0, 0), ZONE).astimezone(UTC)


# ---------------------------------------------------------------- scoring

def valid_probabilities(values):
    """Return an error code, or None when the 80 basis-point values are acceptable."""
    if not isinstance(values, list) or len(values) != NUMBERS:
        return "length"
    if any(type(value) is not int for value in values):
        return "type"
    if any(not 0 <= value <= 10_000 for value in values):
        return "range"
    if sum(values) != TOTAL_BP:
        return "sum"
    return None


def score(probabilities_bp, numbers):
    """Brier score and the mean squared deviation from 25% for one draw."""
    if valid_probabilities(probabilities_bp) is not None or len(set(numbers)) != DRAWN:
        raise KenoError("invalid_score_input")
    drawn = set(numbers)
    brier = sum((bp / 10_000 - (index + 1 in drawn)) ** 2 for index, bp in enumerate(probabilities_bp)) / NUMBERS
    deviation = sum((bp / 10_000 - 0.25) ** 2 for bp in probabilities_bp) / NUMBERS
    return {"brier": round(brier, 10), "excess_brier": round(brier - REFERENCE_BRIER, 10),
            "deviation": round(deviation, 10)}


def probability_list(answer):
    """The 80 values in number order from a model answer (named n1..n80, or the older array)."""
    if not isinstance(answer, dict):
        return None
    if "probabilities_bp" in answer:
        return answer["probabilities_bp"]
    names = [f"n{number}" for number in range(1, NUMBERS + 1)]
    return [answer[name] for name in names] if all(name in answer for name in names) else None


def top_numbers(probabilities_bp):
    """The ten highest-ranked numbers; ties are broken by the smaller number."""
    return [number for number, _ in sorted(((index + 1, bp) for index, bp in enumerate(probabilities_bp)),
                                           key=lambda pair: (-pair[1], pair[0]))[:TOP]]


def reference_forecast():
    return [REFERENCE_BP] * NUMBERS


# ---------------------------------------------------------------- state helpers

def active_results(ledger):
    records = ledger.records("keno-results")
    replaced = {record["supersedes"] for record in records if record["supersedes"]}
    return {record["date"]: record for record in records if record["id"] not in replaced}


def draw_window(results, before, limit=WINDOW):
    dates = sorted(day for day in results if day < before)[-limit:]
    return dates


def results_known_at(ledger, moment):
    """The active results as they were visible at `moment`, rebuilt from first-seen times."""
    visible = [record for record in ledger.records("keno-results") if instant(record["first_seen_at"]) <= moment]
    replaced = {record["supersedes"] for record in visible if record["supersedes"]}
    return {record["date"]: record for record in visible if record["id"] not in replaced}


def reconstruct_input(ledger, target, closed_at):
    """The frozen input of a forecast, rebuilt from the records. A later row or correction cannot change it."""
    return input_snapshot(results_known_at(ledger, closed_at), target)


def frequencies(results, dates):
    counts = [0] * NUMBERS
    for day in dates:
        for number in results[day]["numbers"]:
            counts[number - 1] += 1
    return counts


def input_snapshot(results, target):
    dates = draw_window(results, target.isoformat())
    return {"rules": RULES, "target_date": target.isoformat(), "draws_counted": len(dates),
            "window_dates": dates, "frequencies": frequencies(results, dates)}


def sha(value):
    return hashlib.sha256(stable_json(value).encode()).hexdigest()


def build_memory(ledger, cutoff):
    """Code-made summary of the last closed live B cases, known at the cutoff."""
    evaluations = [item for item in ledger.records("keno-evaluations")
                   if item["variant"] == "b" and item["live"] and instant(item["evaluated_at"]) <= cutoff]
    replaced = {item["supersedes"] for item in evaluations if item["supersedes"]}
    current = sorted((item for item in evaluations if item["id"] not in replaced),
                     key=lambda item: (item["date"], item["id"]))[-WINDOW:]
    if not current:
        text = "Még nincs lezárt saját eset, ezért nincs visszacsatolt hiba."
        stats = {"cases": 0, "mean_excess_brier": None, "mean_deviation": None, "mean_top10_hits": None,
                 "recent_top10_hits": []}
    else:
        stats = {"cases": len(current),
                 "mean_excess_brier": round(sum(item["excess_brier"] for item in current) / len(current), 8),
                 "mean_deviation": round(sum(item["deviation"] for item in current) / len(current), 8),
                 "mean_top10_hits": round(sum(item["top10_hits"] for item in current) / len(current), 4),
                 "recent_top10_hits": [item["top10_hits"] for item in current[-RECENT_HITS:]]}
        text = (f"Az utolsó {stats['cases']} lezárt saját előrejelzés átlagos Brier-különbsége a 25%-os referenciához "
                f"képest {stats['mean_excess_brier']:+.6f} (a pozitív érték rosszabb). A 25%-tól vállalt átlagos "
                f"négyzetes eltérés {stats['mean_deviation']:.6f}. A tíz legmagasabbra rangsorolt számod átlagos találatszáma "
                f"{stats['mean_top10_hits']:.2f}, véletlenül is ennyi várható (2,50, napi szórás kb. 1,3). Az utolsó napok "
                f"találatszámai: {', '.join(str(hits) for hits in stats['recent_top10_hits'])}. Szabályos húzásnál a helyes "
                "alapbecslés minden számra 25%, a találatszám ingadozása pedig szerencse.")
    memory = {"version": MEMORY_VERSION, **stats, "text": text, "evaluation_ids": [item["id"] for item in current]}
    return {**memory, "sha256": sha(memory)}


# ---------------------------------------------------------------- import

def ingest(ledger, body, meta, now, source_url=SOURCE_URL):
    """Store new or revised results from a download and one import report. Never rescored from
    unrelated rows: only the dates present in this download can change."""
    download = hashlib.sha256(body).hexdigest()
    stamp = now.strftime("%Y%m%dt%H%M%S")
    report = {"downloaded_at": timestamp(now), "source_url": source_url, "download_sha256": download,
              "bytes": len(body), "parser_version": PARSER_VERSION, "meta": meta, "new_results": [],
              "revisions": [], "conflict_dates": [], "status": "ok"}
    try:
        parsed = parse_archive(body)
    except KenoError as error:
        report.update(status="error", error=str(error))
        ledger.put("keno-imports", f"keno-import-{stamp}-{download[:8]}", report)
        return report
    today = local_today(now)
    floor = today - timedelta(days=INGEST_DAYS)
    active = active_results(ledger)
    report |= {"rows": parsed["rows"], "undated_rows": parsed["undated"], "invalid_rows": parsed["invalid"],
               "invalid_samples": parsed["invalid_samples"], "duplicate_rows": parsed["duplicates_same"],
               "conflict_dates": sorted(parsed["conflicts"]), "valid_dated_rows": len(parsed["draws"]),
               "future_dates_ignored": 0}
    for iso, draw in sorted(parsed["draws"].items()):
        day = date.fromisoformat(iso)
        if day > today:
            report["future_dates_ignored"] += 1
            continue
        known = active.get(iso)
        if known is None and day < floor:
            continue
        if known is not None and known["numbers"] == draw["numbers"]:
            continue
        previous = known["id"] if known else None
        key = f"keno-{iso}-{identifier([iso, draw['numbers'], previous])[:12]}"
        ledger.put("keno-results", key, {
            "draw_id": f"keno:{iso}", "date": iso, "numbers": draw["numbers"], "supersedes": previous,
            "source_url": source_url, "first_seen_at": timestamp(now), "row_sha256": draw["row_sha256"],
            "source_row": draw["source_row"], "parser_version": PARSER_VERSION, "download_sha256": download})
        report["revisions" if known else "new_results"].append(key)
    informative = bool(report["new_results"] or report["revisions"] or report["conflict_dates"] or report["invalid_rows"])
    first_today = not any(local_today(instant(item["downloaded_at"])) == today for item in ledger.records("keno-imports"))
    if informative or first_today:  # repeated attempts on the same day leave no empty reports behind
        ledger.put("keno-imports", f"keno-import-{stamp}-{download[:8]}", report)
    return report


# ---------------------------------------------------------------- forecasts

def forecast_key(target, variant):
    return f"keno-{target.isoformat()}-{variant}"


def series_id(variant, model=None):
    if variant == "reference" or not model:
        return "reference"
    return identifier([variant, model["provider"], model["model"], model["output_format"],
                       model["prompt_sha256"], MEMORY_VERSION if variant == "b" else 1])[:16]


def issue_reference(ledger, now, target, run_id=None, input_sha=None, closed_at=None, draw_count=0):
    key = forecast_key(target, "reference")
    if ledger.get("keno-forecasts", key):
        return key, False
    values = reference_forecast()
    ledger.put("keno-forecasts", key, {
        "target_date": target.isoformat(), "variant": "reference", "series": "reference", "status": "valid",
        "probabilities_bp": values, "top10": top_numbers(values), "generated_at": timestamp(now),
        "input_closed_at": timestamp(closed_at or now), "input_sha256": input_sha, "input_draw_count": draw_count,
        "workflow_run": run_id})
    return key, True


def model_identity(client, prompts):
    return {"provider": client.provider, "model": client.name, "output_format": client.output_format,
            "prompt_sha256": hashlib.sha256(prompts["keno"].encode()).hexdigest(),
            "parameters": {"max_output_tokens": client.settings["max_output_tokens"]}}


def reserve(ledger, now, target, variant, payload, memory, run_id, attempt, identity):
    """Durably reserve a model call before it is made, so a crash can never lead to a silent resend."""
    key = forecast_key(target, variant)
    if ledger.get("keno-requests", key) or ledger.get("keno-forecasts", key):
        return False
    request = {**payload, **({"feedback_memory": memory["text"]} if memory else {})}
    ledger.put("keno-requests", key, {
        "target_date": target.isoformat(), "variant": variant, "reserved_at": timestamp(now),
        "workflow_run": run_id, "attempt": attempt, "input_sha256": sha(payload), "request": request,
        "request_sha256": sha(request), "memory": memory, "model": identity})
    return True


def record_forecast(ledger, now, request, status, **extra):
    target = date.fromisoformat(request["target_date"])
    key = forecast_key(target, request["variant"])
    if ledger.get("keno-forecasts", key):
        return key
    identity = request["model"]
    values = extra.pop("probabilities_bp", None)
    ledger.put("keno-forecasts", key, {
        "target_date": request["target_date"], "variant": request["variant"],
        "series": series_id(request["variant"], identity), "status": status,
        "probabilities_bp": values if status == "valid" else None,
        "top10": top_numbers(values) if status == "valid" else None,
        "generated_at": timestamp(now), "input_closed_at": request["reserved_at"],
        "input_sha256": request["input_sha256"], "request_sha256": request["request_sha256"],
        "input_draw_count": request["request"]["draws_counted"], "workflow_run": request["workflow_run"],
        "memory": request["memory"], "model": identity, **extra})
    return key


def call_models(ledger, now, client_factory, prompts, run_id, attempt):
    """Make each reserved call at most once; anything uncertain becomes a recorded gap."""
    outcomes = {}
    for request in sorted(ledger.records("keno-requests"), key=lambda item: item["id"]):
        target = date.fromisoformat(request["target_date"])
        if ledger.get("keno-forecasts", request["id"]):
            continue
        if (request["workflow_run"], request["attempt"]) != (run_id, attempt):
            outcomes[request["id"]] = record_forecast(ledger, now, request, "missing", reason="uncertain_outcome")
            continue
        if now >= deadline_utc(target):
            outcomes[request["id"]] = record_forecast(ledger, now, request, "missing", reason="after_deadline")
            continue
        try:
            client = client_factory()
        except Exception as error:  # a configuration problem is a gap, not a guess
            outcomes[request["id"]] = record_forecast(ledger, now, request, "missing",
                                                      reason=f"configuration:{type(error).__name__}")
            continue
        try:
            value = client.call("keno", request["request"])
        except Exception as error:
            status = "invalid" if getattr(client, "response_received", False) else "missing"
            outcomes[request["id"]] = record_forecast(
                ledger, now, request, status, reason=str(error)[:80], usage=getattr(client, "last_usage", None))
            continue
        usage = getattr(client, "last_usage", None)
        values = probability_list(value)
        problem = valid_probabilities(values)
        if problem:
            outcomes[request["id"]] = record_forecast(ledger, now, request, "invalid", reason=problem,
                                                      raw_response=value, usage=usage)
        else:
            outcomes[request["id"]] = record_forecast(ledger, now, request, "valid", usage=usage,
                                                      probabilities_bp=values)
    return outcomes


def issue(ledger, now, results, run_id=None, ab=False, phase="all", client_factory=None, prompts=None, attempt=None):
    """Publish tomorrow's evening-draw forecasts. There is no way to issue for a past date."""
    today = local_today(now)
    target = today + timedelta(days=1)
    summary = {"target": target.isoformat(), "created": [], "skipped": None}
    if now >= deadline_utc(target):
        summary["skipped"] = "after_deadline"
        return summary
    if target.isoformat() in results:
        summary["skipped"] = "missed_result_already_known"
        return summary
    if phase in {"reserve", "all"}:
        snapshot = input_snapshot(results, target)
        key, created = issue_reference(ledger, now, target, run_id, sha(snapshot), now, snapshot["draws_counted"])
        if created:
            summary["created"].append(key)
        if ab and prompts is not None and client_factory is not None:
            try:
                identity = model_identity(client_factory(), prompts)
            except Exception as error:
                identity = {"provider": None, "model": None, "output_format": None, "prompt_sha256": None,
                            "parameters": {}, "error": type(error).__name__}
            memory = build_memory(ledger, now)
            for variant in MODEL_VARIANTS:
                if reserve(ledger, now, target, variant, snapshot, memory if variant == "b" else None,
                           run_id, attempt, identity):
                    summary["created"].append(f"reserved:{variant}")
    if phase in {"call", "all"} and ab and client_factory is not None and prompts is not None:
        outcomes = call_models(ledger, now, client_factory, prompts, run_id, attempt)
        summary["created"] += [f"called:{key}" for key in outcomes]
    return summary


# ---------------------------------------------------------------- publication and evaluation

def record_publication(ledger, forecast_ids, commit, pushed_at, run_id=None):
    key = f"keno-pub-{commit[:12]}-{identifier(sorted(forecast_ids))[:8]}"
    if ledger.get("keno-publications", key):
        return key
    ledger.put("keno-publications", key, {
        "commit": commit, "pushed_at": timestamp(pushed_at), "forecast_ids": sorted(forecast_ids),
        "workflow_run": run_id})
    return key


def first_publication(ledger, forecast_id):
    found = [item for item in ledger.records("keno-publications") if forecast_id in item["forecast_ids"]]
    return min(found, key=lambda item: instant(item["pushed_at"]), default=None)


def live_status(forecast, publication):
    deadline = deadline_utc(date.fromisoformat(forecast["target_date"]))
    if publication is None:
        return False, "unverified"
    if instant(forecast["generated_at"]) >= deadline or instant(publication["pushed_at"]) >= deadline:
        return False, "late"
    return True, "ok"


def evaluate(ledger, now):
    """Score every valid forecast against the active result. A revised result adds a new active
    evaluation and keeps the old one as history; nothing already issued is rewritten."""
    created = 0
    results = active_results(ledger)
    evaluations = ledger.records("keno-evaluations")
    replaced = {item["supersedes"] for item in evaluations if item["supersedes"]}
    current = {item["forecast_id"]: item for item in evaluations if item["id"] not in replaced}
    for forecast in ledger.records("keno-forecasts"):
        result = results.get(forecast["target_date"])
        if forecast["status"] != "valid" or result is None:
            continue
        previous = current.get(forecast["id"])
        if previous and previous["result_id"] == result["id"]:
            continue
        publication = first_publication(ledger, forecast["id"])
        live, reason = live_status(forecast, publication)
        key = f"keno-eval-{identifier([forecast['id'], result['id']])[:20]}"
        if ledger.get("keno-evaluations", key):
            continue
        ledger.put("keno-evaluations", key, {
            "forecast_id": forecast["id"], "result_id": result["id"], "date": forecast["target_date"],
            "variant": forecast["variant"], "series": forecast["series"], **score(forecast["probabilities_bp"], result["numbers"]),
            "top10_hits": len(set(forecast["top10"]) & set(result["numbers"])), "live": live, "live_reason": reason,
            "publication_id": publication["id"] if publication else None,
            "supersedes": previous["id"] if previous else None, "evaluated_at": timestamp(now)})
        created += 1
    return created


# ---------------------------------------------------------------- historical replay

def replay(draws, strategy=None):
    """Chronological replay on dated rows. Row i only sees rows before it. This proves nothing
    about when each draw was really published, so it is labelled historical and stores nothing."""
    strategy = strategy or (lambda history, day: reference_forecast())
    seen, rows = {}, []
    history = MappingProxyType(seen)  # a read-only view; a row is added only after it was scored
    for day in sorted(draws):
        values = strategy(history, day)
        outcome = score(values, draws[day])
        rows.append({"date": day, "history_size": len(seen), **outcome})
        seen[day] = draws[day]
    count = len(rows)
    return {"label": "történeti", "draws": count,
            "mean_brier": round(sum(row["brier"] for row in rows) / count, 10) if count else None,
            "mean_excess_brier": round(sum(row["excess_brier"] for row in rows) / count, 10) if count else None,
            "mean_deviation": round(sum(row["deviation"] for row in rows) / count, 10) if count else None,
            "rows": rows}


def draws_from_html(body):
    parsed = parse_archive(body)
    return {iso: draw["numbers"] for iso, draw in parsed["draws"].items()}, parsed


# ---------------------------------------------------------------- report

def mean(values):
    return sum(values) / len(values) if values else None


def fmt(value, digits=6, signed=False):
    if value is None:
        return "–"
    return f"{value:+.{digits}f}" if signed else f"{value:.{digits}f}"


def report(ledger, now):
    results = active_results(ledger)
    forecasts = ledger.records("keno-forecasts")
    evaluations = ledger.records("keno-evaluations")
    replaced = {item["supersedes"] for item in evaluations if item["supersedes"]}
    current = [item for item in evaluations if item["id"] not in replaced]
    imports = ledger.records("keno-imports")
    today = local_today(now)
    live = [item for item in current if item["live"]]
    lines = ["# ADAM Kenó-labor", "",
             "Negatív kontroll: szabályos, független húzásnál minden szám helyes becslése 25%. A cél nem a találat, "
             "hanem az, hogy a rendszer kevesebb bizonyíték nélküli eltérést vállaljon. Azonos vagy gyengébb eredmény "
             "is teljes értékű kísérleti eredmény. Nincs fogadás, nincs ajánlás.", ""]
    series_start = min((item["target_date"] for item in forecasts), default=None)
    missed = sorted(day for day in results if series_start and day >= series_start
                    and not any(item["target_date"] == day and item["variant"] == "reference" for item in forecasts))
    due = sorted({item["target_date"] for item in forecasts if item["target_date"] <= today.isoformat()})
    lines += ["## Működés", "",
              f"- Esedékes (kiadott és lejárt) nap: {len(due)}, lezárt élő értékelés (nap és változat párok): {len(live)}",
              f"- Késői vagy nem igazolt közzététel (nem élő): {sum(not item['live'] for item in current)}",
              f"- Kihagyott nap (nincs időben kiadott becslés): {len(missed)}"
              + (f" ({', '.join(missed[:5])}{'…' if len(missed) > 5 else ''})" if missed else ""),
              f"- Hibás modellválasz: {sum(item['status'] == 'invalid' for item in forecasts)}, "
              f"hiányzó modellválasz: {sum(item['status'] == 'missing' for item in forecasts)}",
              f"- Eredményrevízió: {sum(bool(item['supersedes']) for item in ledger.records('keno-results'))}"]
    delays = []
    for item in ledger.records("keno-results"):
        # Only live observations count; the first import backfills old days and says nothing about delay.
        if not item["supersedes"] and series_start and item["date"] >= series_start:
            published = deadline_utc(date.fromisoformat(item["date"]) + timedelta(days=1))
            delays.append((instant(item["first_seen_at"]) - published).total_seconds() / 3600)
    if delays:
        lines.append(f"- Forráskésés (első észlelés a húzás napja utáni éjfélhez képest): "
                     f"medián {sorted(delays)[len(delays) // 2]:.1f} óra, legnagyobb {max(delays):.1f} óra")
    lines += ["", "## Eredmények (csak élő, időben közzétett becslések)", "",
              "| Változat | Sorozat | Lezárt nap | Brier | Különbség a referenciától | Eltérés 25%-tól | Top 10 találat |",
              "| --- | --- | --- | --- | --- | --- | --- |"]
    groups = {}
    for item in live:
        groups.setdefault((item["variant"], item["series"]), []).append(item)
    for (variant, series), rows in sorted(groups.items()):
        lines.append(f"| {variant} | `{series}` | {len(rows)} | {fmt(mean([r['brier'] for r in rows]))} "
                     f"| {fmt(mean([r['excess_brier'] for r in rows]), 6, True)} "
                     f"| {fmt(mean([r['deviation'] for r in rows]))} | {fmt(mean([r['top10_hits'] for r in rows]), 2)} |")
    if not groups:
        lines.append("| – | – | 0 | – | – | – | – |")
    lines += ["", f"A referencia Brier-pontja minden szabályos húzáson pontosan {REFERENCE_BRIER}. A Brier-pontszámnál a "
              "kisebb a jobb. A \"Különbség a referenciától\" a vállalt többlet-Brier."]
    by_date = {}
    for item in live:
        by_date.setdefault(item["date"], {})[item["variant"]] = item
    paired = [(row["a"], row["b"]) for row in by_date.values() if "a" in row and "b" in row]
    lines += ["", "## A és B párosított összevetése", ""]
    if paired:
        difference = [b["brier"] - a["brier"] for a, b in paired]
        lines += [f"- Közös húzások száma: {len(paired)}",
                  f"- B mínusz A átlagos Brier: {fmt(mean(difference), 6, True)} (negatív érték a visszacsatolás javára szól)",
                  f"- Átlagos eltérés 25%-tól: A {fmt(mean([a['deviation'] for a, _ in paired]))}, "
                  f"B {fmt(mean([b['deviation'] for _, b in paired]))}"]
        if len(paired) < 30:
            lines.append("- 30 közös nap alatt az eredmény csak működési próba, nem következtetés.")
    else:
        lines.append("Még nincs közös, élő A–B nap.")
    lines += ["", "## Forrás és hibajegyzék", ""]
    if imports:
        latest = max(imports, key=lambda item: item["downloaded_at"])
        lines.append(f"- Utolsó letöltés: {latest['downloaded_at']} ({latest['status']}), sorok: "
                     f"{latest.get('rows', '–')}, dátum nélküli régi sor: {latest.get('undated_rows', '–')}, "
                     f"érvénytelen: {sum(latest.get('invalid_rows', {}).values()) if latest.get('invalid_rows') else 0}")
        conflicts = sorted({day for item in imports for day in item.get("conflict_dates", [])})
        if conflicts:
            lines.append(f"- Ütköző azonos dátumú sorok (adathiba, a nap függőben): {', '.join(conflicts[:10])}")
    stale = sorted(day for day in due if day not in results
                   and today - date.fromisoformat(day) >= timedelta(days=PENDING_ALERT_DAYS))
    lines.append(f"- Két napnál régebbi, még lezáratlan nap (pótolható): {', '.join(stale) if stale else 'nincs'}")
    lines += ["", f"Készült: {timestamp(now)}"]
    return "\n".join(lines) + "\n"


def write_if_changed(path, text):
    """Write the report unless only its last line (the timestamp) differs, to avoid empty commits."""
    old = path.read_text(encoding="utf-8") if path.exists() else ""
    if old.rsplit(chr(10), 2)[0] != text.rsplit(chr(10), 2)[0]:
        atomic_text(path, text)


# ---------------------------------------------------------------- command line

def verify_remote(state, commit):
    """True when the commit is on the remote keno-lab branch (after a fetch)."""
    fetch_result = subprocess.run(["git", "fetch", "--no-tags", "origin", "keno-lab"], cwd=state,
                                  capture_output=True, text=True, timeout=120)
    if fetch_result.returncode:
        return False
    contained = subprocess.run(["git", "merge-base", "--is-ancestor", commit, "FETCH_HEAD"], cwd=state,
                               capture_output=True, text=True, timeout=60)
    return contained.returncode == 0


def forecasts_in_commit(state, commit):
    listing = subprocess.run(["git", "ls-tree", "-r", "--name-only", commit, "records/keno-forecasts"], cwd=state,
                             capture_output=True, text=True, timeout=60, check=True).stdout.split()
    return [Path(name).stem for name in listing]


def confirm(ledger, state, commit, now, run_id=None, verify=verify_remote, listing=forecasts_in_commit):
    if not verify(state, commit):
        raise KenoError("commit_not_on_remote")
    covered = {fid for item in ledger.records("keno-publications") for fid in item["forecast_ids"]}
    fresh = [fid for fid in listing(state, commit) if fid not in covered]
    return record_publication(ledger, fresh, commit, now, run_id) if fresh else None


def probe(body, client_factory, now):
    """One model call with the live input and the Keno schema. It records nothing at all, so it can
    show whether a provider accepts the format without using up a day of the experiment."""
    draws = parse_archive(body)["draws"]
    results = {day: {"numbers": draw["numbers"]} for day, draw in draws.items()}
    snapshot = input_snapshot(results, local_today(now) + timedelta(days=1))
    client = client_factory()
    outcome = {"provider": client.provider, "model": client.name, "draws_counted": snapshot["draws_counted"]}
    try:
        values = probability_list(client.call("keno", snapshot))
    except Exception as error:
        return {**outcome, "valid": False, "error": str(error)[:80],
                "detail": getattr(client, "last_error_detail", None)}
    problem = valid_probabilities(values)
    return {**outcome, "valid": problem is None, "error": problem,
            "lowest_bp": None if problem else min(values), "highest_bp": None if problem else max(values),
            "usage": getattr(client, "last_usage", None), "token_window": getattr(client, "last_window", None)}


def client_factory_from_settings():
    from .model import ModelClient
    settings = read_json(ROOT / "config" / "settings.json")
    prompts = read_json(ROOT / "config" / "prompts.json")
    return (lambda: ModelClient({**settings, "max_calls": 2}, prompts)), prompts


def main():
    parser = argparse.ArgumentParser(description="ADAM Kenó-labor")
    parser.add_argument("command", choices=("replay", "run", "report", "confirm", "probe"))
    parser.add_argument("--state", type=Path, default=Path(".adam-keno"))
    parser.add_argument("--html", type=Path, help="Helyi HTML a hálózat helyett")
    parser.add_argument("--mode", choices=("issue", "check"), default="check")
    parser.add_argument("--phase", choices=("reserve", "call", "all"), default="all")
    parser.add_argument("--ab", action="store_true", default=os.environ.get("ADAM_KENO_AB") == "true")
    parser.add_argument("--commit")
    parser.add_argument("--now", type=instant)
    args = parser.parse_args()
    now = args.now or datetime.now(UTC)
    ledger = KenoLedger(args.state)
    run_id, attempt = os.environ.get("GITHUB_RUN_ID", "local"), os.environ.get("GITHUB_RUN_ATTEMPT", "1")
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if args.command == "replay":
        if not args.html:
            parser.error("replay requires --html")
        draws, parsed = draws_from_html(args.html.read_bytes())
        result = replay(draws)
        text = (f"# Történeti visszajátszás (nem élő)\n\nA mai archívumból végzett visszateszt, nem bizonyítja a régi "
                f"közlés tényleges elérhetőségét.\n\n- Húzás: {result['draws']}\n- Átlagos Brier: {result['mean_brier']}\n"
                f"- Átlagos eltérés 25%-tól: {result['mean_deviation']}\n- Dátum nélküli régi sor (kihagyva): {parsed['undated']}\n")
        args.state.mkdir(parents=True, exist_ok=True)
        atomic_text(args.state / "historical-replay.md", text)
        print(text, end="")
        return 0
    if args.command == "probe":
        body = args.html.read_bytes() if args.html else fetch()[0]
        factory, _ = client_factory_from_settings()
        result = probe(body, factory, now)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result["valid"] else 1
    if args.command == "confirm":
        if not args.commit:
            parser.error("confirm requires --commit")
        print(confirm(ledger, args.state, args.commit, now, run_id) or "nothing to confirm")
        return 0
    failed = False
    if args.command == "run":
        try:
            if args.html:
                body, meta = args.html.read_bytes(), {}
            else:
                body, meta = fetch()
            summary = ingest(ledger, body, meta, now)
            print("import:", json.dumps({"status": summary["status"], "new": len(summary["new_results"]),
                                         "revisions": len(summary["revisions"]),
                                         "conflicts": summary["conflict_dates"]}, ensure_ascii=False))
        except (OSError, KenoError, ValueError) as error:
            failed = True
            print(f"import failed: {type(error).__name__}: {error}", file=sys.stderr)
        print("evaluations:", evaluate(ledger, now))
        if args.mode == "issue":
            factory, prompts = (None, None)
            if args.ab:
                factory, prompts = client_factory_from_settings()
            print("issue:", json.dumps(issue(ledger, now, active_results(ledger), run_id, args.ab, args.phase,
                                             factory, prompts, attempt), ensure_ascii=False))
            print("evaluations:", evaluate(ledger, now))
    text = report(ledger, now)
    args.state.mkdir(parents=True, exist_ok=True)
    write_if_changed(args.state / "README.md", text)
    if args.command == "report":
        print(text, end="")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
