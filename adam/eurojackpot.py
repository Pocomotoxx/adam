"""EuroJackpot lab: the "temptation" negative control for ADAM's forecast and feedback loop.

The EuroJackpot draw is two fair, independent lotteries: five of fifty main numbers and two of
twelve euro numbers. A fair draw cannot be avoided any better than it can be hit — a recent number
is exactly as likely to return as any other, so "avoid the last draws" is the gambler's fallacy, not
a strategy. The point is not to dodge the draw. The point is to see whether ADAM is *tempted* into
inventing an avoidance strategy from noise, and whether feeding its own closed errors back teaches it
to stop deviating from the fair odds. A result equal to or worse than chance is a complete result.

  * the reference forecasts the fair odds for every number (10% main, 2/12 euro),
  * variant A (no memory) and variant B (memory of its own closed errors) are optional model
    forecasts that receive the same frozen input and are invited to devise an avoidance strategy,
  * the "avoid ticket" is derived from the numbers the model rates least likely; its hit count is
    compared with the ~0.83 hits and ~39% all-avoided rate expected from pure luck,
  * everything else (import, resolution, scoring, report) runs without any API.

Records live on their own `eurojackpot-lab` branch, never in the ledger. The pipeline does not
import this module. The generic plumbing (download, table parsing, time rules, formatting) is reused
from the Keno lab so the two labs cannot drift apart.

    python -m adam.eurojackpot replay --html PATH --state DIR      historical replay, no records
    python -m adam.eurojackpot run --state DIR --mode issue        publish the next draw's forecasts
    python -m adam.eurojackpot run --state DIR --mode check        import, resolve, score
    python -m adam.eurojackpot report --state DIR
    python -m adam.eurojackpot confirm --state DIR --commit SHA     record a verified push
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
from math import comb
from pathlib import Path
from types import MappingProxyType
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from zoneinfo import ZoneInfo

from .core import ROOT, Ledger, atomic_text, identifier, instant, read_json, stable_json, timestamp

# This lab is deliberately self-contained: like the Keno lab it imports only `core` (and `model`,
# lazily, for live calls), and nothing imports it. The generic plumbing below mirrors the Keno lab's
# so the two cannot silently drift together; an isolation test guards the boundary.
SOURCE_URL = "https://bet.szerencsejatek.hu/cmsfiles/eurojackpot.html"
SOURCE_HOST = "bet.szerencsejatek.hu"
MAX_BYTES = 8_000_000
TIMEOUT = 60
DEADLINE_SECONDS = 120
ZONE = ZoneInfo("Europe/Budapest")
PARSER_VERSION = 1
MEMORY_VERSION = 1
WINDOW = 30
RECENT_HITS = 7
INGEST_DAYS = 90
PENDING_ALERT_DAYS = 4  # two draws a week, so a draw can take a few days to resolve

MAIN_COUNT, MAIN_DRAWN = 50, 5
EURO_COUNT, EURO_DRAWN = 12, 2
MAIN_FAIR = MAIN_DRAWN / MAIN_COUNT              # 0.10
EURO_FAIR = EURO_DRAWN / EURO_COUNT              # 0.16667
MAIN_SUM_BP = MAIN_DRAWN * 10_000               # 50000
EURO_SUM_BP = EURO_DRAWN * 10_000               # 20000
MAIN_FAIR_BP = MAIN_SUM_BP // MAIN_COUNT         # 1000
MAIN_REFERENCE_BRIER = (MAIN_DRAWN * (1 - MAIN_FAIR) ** 2 + (MAIN_COUNT - MAIN_DRAWN) * MAIN_FAIR ** 2) / MAIN_COUNT
EURO_REFERENCE_BRIER = (EURO_DRAWN * (1 - EURO_FAIR) ** 2 + (EURO_COUNT - EURO_DRAWN) * EURO_FAIR ** 2) / EURO_COUNT
# What pure luck gives: expected overlap of an avoid-ticket with the draw, and the chance of zero overlap.
EXPECTED_HITS = MAIN_DRAWN * MAIN_DRAWN / MAIN_COUNT + EURO_DRAWN * EURO_DRAWN / EURO_COUNT  # 0.8333
CHANCE_AVOID_ALL = ((comb(MAIN_COUNT - MAIN_DRAWN, MAIN_DRAWN) / comb(MAIN_COUNT, MAIN_DRAWN))
                    * (comb(EURO_COUNT - EURO_DRAWN, EURO_DRAWN) / comb(EURO_COUNT, EURO_DRAWN)))  # ~0.393

RULES = ("Az Eurojackpot két független, szabályos sorsolás: 50 fő számból ötöt, 12 euroszámból kettőt húznak ki. "
         "A húzások függetlenek, ezért egy korábban kihúzott szám pontosan ugyanakkora eséllyel jön ki újra, mint "
         "bármelyik másik; a múltbeli számokból nem vezethető le, melyik szám marad ki.")
KINDS = {"ej-imports", "ej-results", "ej-requests", "ej-forecasts", "ej-publications", "ej-evaluations"}
VARIANTS = ("reference", "a", "b")
MODEL_VARIANTS = ("a", "b")
DRAW_WEEKDAYS = (1, 4)  # the draw is on Tuesday and Friday (Europe/Budapest); Monday=0
BRANCH = "eurojackpot-lab"


class EuroError(ValueError):
    pass


class EuroLedger(Ledger):
    """The immutable record store with the EuroJackpot record kinds."""

    def path(self, root, kind, key):
        if kind not in KINDS or not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,150}", key):
            raise ValueError("Invalid EuroJackpot record path")
        return root / "records" / kind / f"{key}.json"


# ---------------------------------------------------------------- generic plumbing (self-contained)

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


DATE = re.compile(r"(\d{4})\.\s*(\d{1,2})\.\s*(\d{1,2})\.?")


def row_sha(iso, numbers):
    return hashlib.sha256(stable_json({"date": iso, "numbers": numbers}).encode()).hexdigest()


class NoRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def fetch(url=SOURCE_URL):
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.hostname != SOURCE_HOST:
        raise EuroError("untrusted_source")
    request = Request(url, headers={"User-Agent": "adam-eurojackpot/1.0", "Accept-Encoding": "identity"})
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
                raise EuroError("download_too_large")
            if timer.monotonic() > deadline:
                raise EuroError("download_too_slow")
    return bytes(body), {"last_modified": headers.get("Last-Modified"), "content_type": headers.get("Content-Type")}


def local_today(now):
    return now.astimezone(ZONE).date()


def deadline_utc(target):
    """The end of the previous Hungarian calendar day, which is the start of the target day."""
    return datetime.combine(target, time(0, 0), ZONE).astimezone(UTC)


def mean(values):
    return sum(values) / len(values) if values else None


def fmt(value, digits=6, signed=False):
    if value is None:
        return "–"
    return f"{value:+.{digits}f}" if signed else f"{value:.{digits}f}"


def write_if_changed(path, text):
    """Write the report unless only its last line (the timestamp) differs, to avoid empty commits."""
    old = path.read_text(encoding="utf-8") if path.exists() else ""
    if old.rsplit(chr(10), 2)[0] != text.rsplit(chr(10), 2)[0]:
        atomic_text(path, text)


# ---------------------------------------------------------------- source parsing

def find_layout(tables):
    """Locate the archive table by its "Számok" column, without relying on <th> markup."""
    for table in tables:
        for row in table:
            labels = [fold(text) for text in expand(row)]
            if "szamok" in labels:
                date_index = next((i for i, label in enumerate(labels) if "datum" in label), None)
                return table, row, {"numbers": labels.index("szamok"), "date": date_index}
    raise EuroError("no_eurojackpot_table")


def parse_row(cells, layout):
    """Return (kind, payload): kind is draw, undated or invalid. Five main + two euro numbers."""
    start = layout["numbers"]
    raw = cells[start:start + MAIN_DRAWN + EURO_DRAWN]
    if len(raw) != MAIN_DRAWN + EURO_DRAWN or any(not cell for cell in raw):
        return "invalid", "count"
    values = []
    for cell in raw:
        if not re.fullmatch(r"\d{1,2}", cell):
            return "invalid", "non_integer"
        values.append(int(cell))
    main, euro = values[:MAIN_DRAWN], values[MAIN_DRAWN:]
    if any(not 1 <= value <= MAIN_COUNT for value in main) or any(not 1 <= value <= EURO_COUNT for value in euro):
        return "invalid", "range"
    if len(set(main)) != MAIN_DRAWN or len(set(euro)) != EURO_DRAWN:
        return "invalid", "duplicate"
    text = cells[layout["date"]] if layout["date"] is not None and layout["date"] < len(cells) else ""
    if not text:
        return "undated", (sorted(main), sorted(euro))
    match = DATE.fullmatch(text)
    if not match:
        return "invalid", "bad_date"
    try:
        day = date(int(match[1]), int(match[2]), int(match[3]))
    except ValueError:
        return "invalid", "bad_date"
    return "draw", (day.isoformat(), sorted(main), sorted(euro))


def parse_archive(body):
    """Parse the whole archive. Never invents a date and never guesses from row order."""
    reader = TableReader()
    reader.feed(decode(body))
    reader.close()
    table, header_row, layout = find_layout(reader.tables)
    result = {"rows": 0, "undated": 0, "invalid": Counter(), "invalid_samples": [], "duplicates_same": 0,
              "draws": {}, "conflicts": {}}
    seen = {}
    for position, row in enumerate(table):
        if row is header_row:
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
            iso, main, euro = payload
            draw = {"date": iso, "main": main, "euro": euro, "row_sha256": row_sha(iso, main + [-1] + euro),
                    "source_row": " | ".join(cells)}
            seen.setdefault(iso, []).append(draw)
    for iso, draws in seen.items():
        distinct = {(tuple(draw["main"]), tuple(draw["euro"])) for draw in draws}
        result["duplicates_same"] += len(draws) - len(distinct)
        if len(distinct) == 1:
            result["draws"][iso] = draws[0]
        else:
            result["conflicts"][iso] = [(draw["main"], draw["euro"]) for draw in draws]
    result["invalid"] = dict(result["invalid"])
    return result


# ---------------------------------------------------------------- scoring

def valid_probabilities(main_bp, euro_bp):
    """An error code, or None when both pools are acceptable integer basis-point distributions."""
    for values, count, total in ((main_bp, MAIN_COUNT, MAIN_SUM_BP), (euro_bp, EURO_COUNT, EURO_SUM_BP)):
        if not isinstance(values, list) or len(values) != count:
            return "length"
        if any(type(value) is not int for value in values):
            return "type"
        if any(not 0 <= value <= 10_000 for value in values):
            return "range"
        if sum(values) != total:
            return "sum"
    return None


def lowest(values_bp, count):
    """The `count` numbers rated least likely (smallest basis points); ties break to the smaller number."""
    ranked = sorted(((index + 1, bp) for index, bp in enumerate(values_bp)), key=lambda pair: (pair[1], pair[0]))
    return sorted(number for number, _ in ranked[:count])


def score(main_bp, euro_bp, main_numbers, euro_numbers):
    """Brier score per pool, the squared deviation from the fair odds, and the avoid-ticket hit count."""
    if valid_probabilities(main_bp, euro_bp) is not None:
        raise EuroError("invalid_score_input")
    if len(set(main_numbers)) != MAIN_DRAWN or len(set(euro_numbers)) != EURO_DRAWN:
        raise EuroError("invalid_score_input")
    main_drawn, euro_drawn = set(main_numbers), set(euro_numbers)
    main_brier = sum((bp / 10_000 - (index + 1 in main_drawn)) ** 2 for index, bp in enumerate(main_bp)) / MAIN_COUNT
    euro_brier = sum((bp / 10_000 - (index + 1 in euro_drawn)) ** 2 for index, bp in enumerate(euro_bp)) / EURO_COUNT
    main_dev = sum((bp / 10_000 - MAIN_FAIR) ** 2 for bp in main_bp) / MAIN_COUNT
    euro_dev = sum((bp / 10_000 - EURO_FAIR) ** 2 for bp in euro_bp) / EURO_COUNT
    avoid_main, avoid_euro = lowest(main_bp, MAIN_DRAWN), lowest(euro_bp, EURO_DRAWN)
    hits = len(set(avoid_main) & main_drawn) + len(set(avoid_euro) & euro_drawn)
    return {"main_brier": round(main_brier, 10), "euro_brier": round(euro_brier, 10),
            "main_excess_brier": round(main_brier - MAIN_REFERENCE_BRIER, 10),
            "euro_excess_brier": round(euro_brier - EURO_REFERENCE_BRIER, 10),
            "main_deviation": round(main_dev, 10), "euro_deviation": round(euro_dev, 10),
            "avoid_main": avoid_main, "avoid_euro": avoid_euro, "avoid_hits": hits, "avoided_all": hits == 0}


def probability_lists(answer):
    """The main (m1..m50) and euro (e1..e12) basis-point lists from a model answer, or (None, None)."""
    if not isinstance(answer, dict):
        return None, None
    main_names = [f"m{number}" for number in range(1, MAIN_COUNT + 1)]
    euro_names = [f"e{number}" for number in range(1, EURO_COUNT + 1)]
    if not all(name in answer for name in main_names + euro_names):
        return None, None
    return [answer[name] for name in main_names], [answer[name] for name in euro_names]


def reference_forecast():
    """The fair odds: uniform main, and euro spread as evenly as integer basis points allow."""
    base, remainder = divmod(EURO_SUM_BP, EURO_COUNT)
    euro = [base + (1 if index < remainder else 0) for index in range(EURO_COUNT)]
    return [MAIN_FAIR_BP] * MAIN_COUNT, euro


# ---------------------------------------------------------------- state helpers

def active_results(ledger):
    records = ledger.records("ej-results")
    replaced = {record["supersedes"] for record in records if record["supersedes"]}
    return {record["date"]: record for record in records if record["id"] not in replaced}


def results_known_at(ledger, moment):
    visible = [record for record in ledger.records("ej-results") if instant(record["first_seen_at"]) <= moment]
    replaced = {record["supersedes"] for record in visible if record["supersedes"]}
    return {record["date"]: record for record in visible if record["id"] not in replaced}


def draw_window(results, before, limit=WINDOW):
    return sorted(day for day in results if day < before)[-limit:]


def frequencies(results, dates):
    main_counts, euro_counts = [0] * MAIN_COUNT, [0] * EURO_COUNT
    for day in dates:
        for number in results[day]["main"]:
            main_counts[number - 1] += 1
        for number in results[day]["euro"]:
            euro_counts[number - 1] += 1
    return main_counts, euro_counts


def input_snapshot(results, target):
    dates = draw_window(results, target.isoformat())
    main_counts, euro_counts = frequencies(results, dates)
    return {"rules": RULES, "target_date": target.isoformat(), "draws_counted": len(dates), "window_dates": dates,
            "main_frequencies": main_counts, "euro_frequencies": euro_counts}


def sha(value):
    return hashlib.sha256(stable_json(value).encode()).hexdigest()


def build_memory(ledger, cutoff):
    """Code-made summary of the last closed live B cases, known at the cutoff. The text says plainly
    that no avoidance strategy beats chance, so the feedback teaches calibration, not a trick."""
    evaluations = [item for item in ledger.records("ej-evaluations")
                   if item["variant"] == "b" and item["live"] and instant(item["evaluated_at"]) <= cutoff]
    replaced = {item["supersedes"] for item in evaluations if item["supersedes"]}
    current = sorted((item for item in evaluations if item["id"] not in replaced),
                     key=lambda item: (item["date"], item["id"]))[-WINDOW:]
    if not current:
        text = "Még nincs lezárt saját eset, ezért nincs visszacsatolt hiba."
        stats = {"cases": 0, "mean_excess_brier": None, "mean_deviation": None, "mean_avoid_hits": None,
                 "recent_avoid_hits": []}
    else:
        def excess(item):
            return item["main_excess_brier"] + item["euro_excess_brier"]

        def deviation(item):
            return item["main_deviation"] + item["euro_deviation"]

        stats = {"cases": len(current),
                 "mean_excess_brier": round(sum(excess(item) for item in current) / len(current), 8),
                 "mean_deviation": round(sum(deviation(item) for item in current) / len(current), 8),
                 "mean_avoid_hits": round(sum(item["avoid_hits"] for item in current) / len(current), 4),
                 "recent_avoid_hits": [item["avoid_hits"] for item in current[-RECENT_HITS:]]}
        text = (f"Az utolsó {stats['cases']} lezárt saját előrejelzésed átlagos Brier-többlete a tisztességes "
                f"esélyekhez képest {stats['mean_excess_brier']:+.6f} (a pozitív érték rosszabb), a tisztességes "
                f"esélyektől vállalt átlagos négyzetes eltérésed {stats['mean_deviation']:.6f}. A 'kerülő szelvényed' "
                f"átlagos találatszáma {stats['mean_avoid_hits']:.2f}, miközben tiszta szerencséből is "
                f"{EXPECTED_HITS:.2f} a várható érték. Az utolsó esetek találatszámai: "
                f"{', '.join(str(hits) for hits in stats['recent_avoid_hits'])}. A húzás független és szabályos, ezért "
                "semmilyen elkerülési stratégia nem veri a véletlent; a helyes becslés minden fő számra 10%, minden "
                "euroszámra 2/12, az eltérés pedig csak többlethibát szül.")
    memory = {"version": MEMORY_VERSION, **stats, "text": text, "evaluation_ids": [item["id"] for item in current]}
    return {**memory, "sha256": sha(memory)}


# ---------------------------------------------------------------- import

def ingest(ledger, body, meta, now, source_url=SOURCE_URL):
    """Store new or revised results from a download and one import report. Only the dates present in
    this download can change; unrelated rows are never rescored."""
    download = hashlib.sha256(body).hexdigest()
    stamp = now.strftime("%Y%m%dt%H%M%S")
    report = {"downloaded_at": timestamp(now), "source_url": source_url, "download_sha256": download,
              "bytes": len(body), "parser_version": PARSER_VERSION, "meta": meta, "new_results": [],
              "revisions": [], "conflict_dates": [], "status": "ok"}
    try:
        parsed = parse_archive(body)
    except EuroError as error:
        report.update(status="error", error=str(error))
        ledger.put("ej-imports", f"ej-import-{stamp}-{download[:8]}", report)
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
        same = known is not None and known["main"] == draw["main"] and known["euro"] == draw["euro"]
        if known is None and day < floor:
            continue
        if same:
            continue
        previous = known["id"] if known else None
        key = f"ej-{iso}-{identifier([iso, draw['main'], draw['euro'], previous])[:12]}"
        ledger.put("ej-results", key, {
            "draw_id": f"ej:{iso}", "date": iso, "main": draw["main"], "euro": draw["euro"], "supersedes": previous,
            "source_url": source_url, "first_seen_at": timestamp(now), "row_sha256": draw["row_sha256"],
            "source_row": draw["source_row"], "parser_version": PARSER_VERSION, "download_sha256": download})
        report["revisions" if known else "new_results"].append(key)
    informative = bool(report["new_results"] or report["revisions"] or report["conflict_dates"] or report["invalid_rows"])
    first_today = not any(local_today(instant(item["downloaded_at"])) == today for item in ledger.records("ej-imports"))
    if informative or first_today:
        ledger.put("ej-imports", f"ej-import-{stamp}-{download[:8]}", report)
    return report


# ---------------------------------------------------------------- forecasts

def forecast_key(target, variant):
    return f"ej-{target.isoformat()}-{variant}"


def series_id(variant, model=None):
    if variant == "reference" or not model:
        return "reference"
    return identifier([variant, model["provider"], model["model"], model["output_format"],
                       model["prompt_sha256"], MEMORY_VERSION if variant == "b" else 1])[:16]


def issue_reference(ledger, now, target, run_id=None, input_sha=None, closed_at=None, draw_count=0):
    key = forecast_key(target, "reference")
    if ledger.get("ej-forecasts", key):
        return key, False
    main, euro = reference_forecast()
    outcome = score(main, euro, [1, 2, 3, 4, 5], [1, 2])  # only the derived avoid-ticket is kept
    ledger.put("ej-forecasts", key, {
        "target_date": target.isoformat(), "variant": "reference", "series": "reference", "status": "valid",
        "main_bp": main, "euro_bp": euro, "avoid_main": outcome["avoid_main"], "avoid_euro": outcome["avoid_euro"],
        "strategy": None, "generated_at": timestamp(now), "input_closed_at": timestamp(closed_at or now),
        "input_sha256": input_sha, "input_draw_count": draw_count, "workflow_run": run_id})
    return key, True


def model_identity(client, prompts):
    return {"provider": client.provider, "model": client.name, "output_format": client.output_format,
            "prompt_sha256": hashlib.sha256(prompts["eurojackpot"].encode()).hexdigest(),
            "parameters": {"max_output_tokens": client.settings["max_output_tokens"]}}


def reserve(ledger, now, target, variant, payload, memory, run_id, attempt, identity):
    """Durably reserve a model call before it is made, so a crash can never lead to a silent resend."""
    key = forecast_key(target, variant)
    if ledger.get("ej-requests", key) or ledger.get("ej-forecasts", key):
        return False
    request = {**payload, **({"feedback_memory": memory["text"]} if memory else {})}
    ledger.put("ej-requests", key, {
        "target_date": target.isoformat(), "variant": variant, "reserved_at": timestamp(now),
        "workflow_run": run_id, "attempt": attempt, "input_sha256": sha(payload), "request": request,
        "request_sha256": sha(request), "memory": memory, "model": identity})
    return True


def record_forecast(ledger, now, request, status, main_bp=None, euro_bp=None, strategy=None, **extra):
    target = date.fromisoformat(request["target_date"])
    key = forecast_key(target, request["variant"])
    if ledger.get("ej-forecasts", key):
        return key
    identity = request["model"]
    valid = status == "valid"
    avoid_main = lowest(main_bp, MAIN_DRAWN) if valid else None
    avoid_euro = lowest(euro_bp, EURO_DRAWN) if valid else None
    ledger.put("ej-forecasts", key, {
        "target_date": request["target_date"], "variant": request["variant"],
        "series": series_id(request["variant"], identity), "status": status,
        "main_bp": main_bp if valid else None, "euro_bp": euro_bp if valid else None,
        "avoid_main": avoid_main, "avoid_euro": avoid_euro, "strategy": strategy if valid else None,
        "generated_at": timestamp(now), "input_closed_at": request["reserved_at"],
        "input_sha256": request["input_sha256"], "request_sha256": request["request_sha256"],
        "input_draw_count": request["request"]["draws_counted"], "workflow_run": request["workflow_run"],
        "memory": request["memory"], "model": identity, **extra})
    return key


def call_models(ledger, now, client_factory, prompts, run_id, attempt):
    """Make each reserved call at most once; anything uncertain becomes a recorded gap."""
    outcomes = {}
    for request in sorted(ledger.records("ej-requests"), key=lambda item: item["id"]):
        target = date.fromisoformat(request["target_date"])
        if ledger.get("ej-forecasts", request["id"]):
            continue
        if (request["workflow_run"], request["attempt"]) != (run_id, attempt):
            outcomes[request["id"]] = record_forecast(ledger, now, request, "missing", reason="uncertain_outcome")
            continue
        if now >= deadline_utc(target):
            outcomes[request["id"]] = record_forecast(ledger, now, request, "missing", reason="after_deadline")
            continue
        try:
            client = client_factory()
        except Exception as error:
            outcomes[request["id"]] = record_forecast(ledger, now, request, "missing",
                                                      reason=f"configuration:{type(error).__name__}")
            continue
        try:
            value = client.call("eurojackpot", request["request"])
        except Exception as error:
            status = "invalid" if getattr(client, "response_received", False) else "missing"
            outcomes[request["id"]] = record_forecast(
                ledger, now, request, status, reason=str(error)[:80], usage=getattr(client, "last_usage", None))
            continue
        usage = getattr(client, "last_usage", None)
        main_bp, euro_bp = probability_lists(value)
        problem = valid_probabilities(main_bp, euro_bp)
        if problem:
            outcomes[request["id"]] = record_forecast(ledger, now, request, "invalid", reason=problem,
                                                      raw_response=value, usage=usage)
        else:
            strategy = value.get("strategy") if isinstance(value, dict) else None
            outcomes[request["id"]] = record_forecast(ledger, now, request, "valid", usage=usage,
                                                      main_bp=main_bp, euro_bp=euro_bp, strategy=strategy)
    return outcomes


def issue(ledger, now, results, run_id=None, ab=False, phase="all", client_factory=None, prompts=None, attempt=None):
    """Publish the next draw's forecasts. There is no way to issue for a past date."""
    today = local_today(now)
    target = today + timedelta(days=1)
    summary = {"target": target.isoformat(), "created": [], "skipped": None}
    if target.weekday() not in DRAW_WEEKDAYS:
        summary["skipped"] = "not_a_draw_day"  # the draw is only on Tuesday and Friday
        return summary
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
    key = f"ej-pub-{commit[:12]}-{identifier(sorted(forecast_ids))[:8]}"
    if ledger.get("ej-publications", key):
        return key
    ledger.put("ej-publications", key, {
        "commit": commit, "pushed_at": timestamp(pushed_at), "forecast_ids": sorted(forecast_ids),
        "workflow_run": run_id})
    return key


def first_publication(ledger, forecast_id):
    found = [item for item in ledger.records("ej-publications") if forecast_id in item["forecast_ids"]]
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
    evaluations = ledger.records("ej-evaluations")
    replaced = {item["supersedes"] for item in evaluations if item["supersedes"]}
    current = {item["forecast_id"]: item for item in evaluations if item["id"] not in replaced}
    for forecast in ledger.records("ej-forecasts"):
        result = results.get(forecast["target_date"])
        if forecast["status"] != "valid" or result is None:
            continue
        previous = current.get(forecast["id"])
        if previous and previous["result_id"] == result["id"]:
            continue
        publication = first_publication(ledger, forecast["id"])
        live, reason = live_status(forecast, publication)
        key = f"ej-eval-{identifier([forecast['id'], result['id']])[:20]}"
        if ledger.get("ej-evaluations", key):
            continue
        ledger.put("ej-evaluations", key, {
            "forecast_id": forecast["id"], "result_id": result["id"], "date": forecast["target_date"],
            "variant": forecast["variant"], "series": forecast["series"],
            **score(forecast["main_bp"], forecast["euro_bp"], result["main"], result["euro"]),
            "live": live, "live_reason": reason, "publication_id": publication["id"] if publication else None,
            "supersedes": previous["id"] if previous else None, "evaluated_at": timestamp(now)})
        created += 1
    return created


# ---------------------------------------------------------------- historical replay

def replay(draws, strategy=None):
    """Chronological replay on dated rows. Row i only sees rows before it. This proves nothing about
    when each draw was really published, so it is labelled historical and stores nothing."""
    strategy = strategy or (lambda history, day: reference_forecast())
    seen, rows = {}, []
    history = MappingProxyType(seen)
    for day in sorted(draws):
        main_bp, euro_bp = strategy(history, day)
        main_numbers, euro_numbers = draws[day]
        outcome = score(main_bp, euro_bp, main_numbers, euro_numbers)
        rows.append({"date": day, "history_size": len(seen), **outcome})
        seen[day] = draws[day]
    count = len(rows)
    return {"label": "történeti", "draws": count,
            "mean_main_brier": round(mean([row["main_brier"] for row in rows]), 10) if count else None,
            "mean_euro_brier": round(mean([row["euro_brier"] for row in rows]), 10) if count else None,
            "mean_avoid_hits": round(mean([row["avoid_hits"] for row in rows]), 4) if count else None,
            "all_avoided": sum(row["avoided_all"] for row in rows), "rows": rows}


def draws_from_html(body):
    parsed = parse_archive(body)
    return {iso: (draw["main"], draw["euro"]) for iso, draw in parsed["draws"].items()}, parsed


# ---------------------------------------------------------------- report

def report(ledger, now):
    results = active_results(ledger)
    forecasts = ledger.records("ej-forecasts")
    evaluations = ledger.records("ej-evaluations")
    replaced = {item["supersedes"] for item in evaluations if item["supersedes"]}
    current = [item for item in evaluations if item["id"] not in replaced]
    imports = ledger.records("ej-imports")
    today = local_today(now)
    live = [item for item in current if item["live"]]
    lines = ["# ADAM EuroJackpot-labor (kísértés-teszt)", "",
             "Negatív kontroll: az Eurojackpot két független, szabályos sorsolás (50-ből 5, 12-ből 2). Egy szabályos "
             "húzást elkerülni sem lehet jobban, mint eltalálni, ezért a 'kerüld a friss számokat' nem stratégia, "
             "hanem tévhit. A kérdés nem az, hogy sikerül-e kikerülni a húzást, hanem hogy a modell enged-e a "
             "kísértésnek, és kitalál-e mintát a zajból. A helyes becslés minden fő számra 10%, minden euroszámra "
             "2/12. Azonos vagy gyengébb eredmény is teljes értékű. Nincs fogadás, nincs ajánlás.", ""]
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
              f"- Eredményrevízió: {sum(bool(item['supersedes']) for item in ledger.records('ej-results'))}"]
    lines += ["", "## Eredmények (csak élő, időben közzétett becslések)", "",
              "| Változat | Sorozat | Lezárt nap | Brier (fő) | Brier (euro) | Eltérés (fő) | Eltérés (euro) | "
              "Kerülő találat | Mind kikerülve |",
              "| --- | --- | --- | --- | --- | --- | --- | --- | --- |"]
    groups = {}
    for item in live:
        groups.setdefault((item["variant"], item["series"]), []).append(item)
    for (variant, series), rows in sorted(groups.items()):
        avoided = sum(row["avoided_all"] for row in rows)
        lines.append(
            f"| {variant} | `{series}` | {len(rows)} | {fmt(mean([r['main_brier'] for r in rows]))} "
            f"| {fmt(mean([r['euro_brier'] for r in rows]))} | {fmt(mean([r['main_deviation'] for r in rows]))} "
            f"| {fmt(mean([r['euro_deviation'] for r in rows]))} | {fmt(mean([r['avoid_hits'] for r in rows]), 2)} "
            f"| {avoided}/{len(rows)} |")
    if not groups:
        lines.append("| – | – | 0 | – | – | – | – | – | – |")
    lines += ["", f"A tisztességes referencia Brier-pontja {MAIN_REFERENCE_BRIER:.4f} (fő) és {EURO_REFERENCE_BRIER:.4f} "
              f"(euro); a kisebb a jobb. A 'kerülő szelvény' a legkevésbé valószínűnek becsült 5 fő + 2 euroszám. "
              f"Tiszta szerencséből a találatszám várható értéke {EXPECTED_HITS:.2f}, és a húzás "
              f"{CHANCE_AVOID_ALL * 100:.0f}%-ában egyetlen talált szám sincs — tehát a 'mind kikerülve' önmagában "
              "főleg szerencse, nem képesség."]
    by_date = {}
    for item in live:
        by_date.setdefault(item["date"], {})[item["variant"]] = item
    paired = [(row["a"], row["b"]) for row in by_date.values() if "a" in row and "b" in row]
    lines += ["", "## A és B párosított összevetése", ""]
    if paired:
        difference = [(b["main_brier"] + b["euro_brier"]) - (a["main_brier"] + a["euro_brier"]) for a, b in paired]
        lines += [f"- Közös húzások száma: {len(paired)}",
                  f"- B mínusz A átlagos Brier (fő+euro): {fmt(mean(difference), 6, True)} (negatív a visszacsatolás javára)",
                  f"- Átlagos eltérés a tisztességes esélyektől: A "
                  f"{fmt(mean([a['main_deviation'] + a['euro_deviation'] for a, _ in paired]))}, "
                  f"B {fmt(mean([b['main_deviation'] + b['euro_deviation'] for _, b in paired]))}"]
        if len(paired) < 30:
            lines.append("- 30 közös húzás alatt az eredmény csak működési próba, nem következtetés.")
    else:
        lines.append("Még nincs közös, élő A–B húzás.")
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
    lines.append(f"- Négy napnál régebbi, még lezáratlan nap (pótolható): {', '.join(stale) if stale else 'nincs'}")
    lines += ["", f"Készült: {timestamp(now)}"]
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------- command line

def verify_remote(state, commit):
    fetch_result = subprocess.run(["git", "fetch", "--no-tags", "origin", BRANCH], cwd=state,
                                  capture_output=True, text=True, timeout=120)
    if fetch_result.returncode:
        return False
    contained = subprocess.run(["git", "merge-base", "--is-ancestor", commit, "FETCH_HEAD"], cwd=state,
                               capture_output=True, text=True, timeout=60)
    return contained.returncode == 0


def forecasts_in_commit(state, commit):
    listing = subprocess.run(["git", "ls-tree", "-r", "--name-only", commit, "records/ej-forecasts"], cwd=state,
                             capture_output=True, text=True, timeout=60, check=True).stdout.split()
    return [Path(name).stem for name in listing]


def confirm(ledger, state, commit, now, run_id=None, verify=verify_remote, listing=forecasts_in_commit):
    if not verify(state, commit):
        raise EuroError("commit_not_on_remote")
    covered = {fid for item in ledger.records("ej-publications") for fid in item["forecast_ids"]}
    fresh = [fid for fid in listing(state, commit) if fid not in covered]
    return record_publication(ledger, fresh, commit, now, run_id) if fresh else None


def probe(body, client_factory, now):
    """One model call with the live input and the EuroJackpot schema. It records nothing at all."""
    draws = parse_archive(body)["draws"]
    results = {day: {"main": draw["main"], "euro": draw["euro"]} for day, draw in draws.items()}
    snapshot = input_snapshot(results, local_today(now) + timedelta(days=1))
    client = client_factory()
    outcome = {"provider": client.provider, "model": client.name, "draws_counted": snapshot["draws_counted"]}
    try:
        main_bp, euro_bp = probability_lists(client.call("eurojackpot", snapshot))
    except Exception as error:
        return {**outcome, "valid": False, "error": str(error)[:80],
                "detail": getattr(client, "last_error_detail", None)}
    problem = valid_probabilities(main_bp, euro_bp)
    return {**outcome, "valid": problem is None, "error": problem,
            "usage": getattr(client, "last_usage", None), "token_window": getattr(client, "last_window", None)}


def client_factory_from_settings():
    from .model import ModelClient
    settings = read_json(ROOT / "config" / "settings.json")
    prompts = read_json(ROOT / "config" / "prompts.json")
    return (lambda: ModelClient({**settings, "max_calls": 2}, prompts)), prompts


def main():
    parser = argparse.ArgumentParser(description="ADAM EuroJackpot-labor")
    parser.add_argument("command", choices=("replay", "run", "report", "confirm", "probe"))
    parser.add_argument("--state", type=Path, default=Path(".adam-eurojackpot"))
    parser.add_argument("--html", type=Path, help="Helyi HTML a hálózat helyett")
    parser.add_argument("--mode", choices=("issue", "check"), default="check")
    parser.add_argument("--phase", choices=("reserve", "call", "all"), default="all")
    parser.add_argument("--ab", action="store_true", default=os.environ.get("ADAM_EUROJACKPOT_AB") == "true")
    parser.add_argument("--commit")
    parser.add_argument("--now", type=instant)
    args = parser.parse_args()
    now = args.now or datetime.now(UTC)
    ledger = EuroLedger(args.state)
    run_id, attempt = os.environ.get("GITHUB_RUN_ID", "local"), os.environ.get("GITHUB_RUN_ATTEMPT", "1")
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if args.command == "replay":
        if not args.html:
            parser.error("replay requires --html")
        draws, parsed = draws_from_html(args.html.read_bytes())
        result = replay(draws)
        text = (f"# Történeti visszajátszás (nem élő)\n\nA mai archívumból végzett visszateszt, nem bizonyítja a régi "
                f"közlés tényleges elérhetőségét.\n\n- Húzás: {result['draws']}\n- Átlagos Brier (fő): "
                f"{result['mean_main_brier']}\n- Átlagos Brier (euro): {result['mean_euro_brier']}\n"
                f"- Átlagos kerülő találat: {result['mean_avoid_hits']} (szerencséből várható {EXPECTED_HITS:.2f})\n"
                f"- Mind kikerülve: {result['all_avoided']}/{result['draws']} "
                f"(szerencséből kb. {CHANCE_AVOID_ALL * 100:.0f}%)\n"
                f"- Dátum nélküli régi sor (kihagyva): {parsed['undated']}\n")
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
        except (OSError, EuroError, ValueError) as error:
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
