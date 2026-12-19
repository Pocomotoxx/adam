"""Threat-map lab: short-horizon forecasting on the Radware Live Threat Map.

Unlike the Keno and EuroJackpot negative controls, this is a genuine forecasting domain: the
public threat-map rankings carry real structure (persistence) AND real volatility, so there is a
frequency baseline for a model to beat. The lab asks a handful of binary, resolvable questions about
the day-interval state a week ahead, scores them with Brier against the frequency baseline, and lets
a model (Amazon Ergo, via OpenRouter, wired only here) try to beat that baseline.

  * the reference forecasts each question's recent frequency (Laplace-smoothed),
  * the model variant receives the same frozen history and forecasts its own probabilities,
  * ADAM stores its own daily observation of the source, because the API shows only a rolling
    window and keeps no archive; a forecast is resolved against the observation of its target day.

The data comes from clean JSON endpoints (no API key, server-side fetchable). Records live on their
own `threatmap-lab` branch, never in the ledger. The pipeline does not import this module, and this
module imports only `core` (and `model`, lazily, for the live call).

    python -m adam.threatmap run --state DIR --mode observe          fetch and store today's snapshot, score
    python -m adam.threatmap run --state DIR --mode issue            publish next week's forecasts
    python -m adam.threatmap report --state DIR
    python -m adam.threatmap confirm --state DIR --commit SHA
"""
import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import time as timer
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from zoneinfo import ZoneInfo

from .core import ROOT, Ledger, atomic_text, identifier, instant, read_json, stable_json, timestamp

SOURCE = "https://livethreatmap.radware.com/api"
SOURCE_HOST = "livethreatmap.radware.com"
ORG_SUFFIX = ".radware.com"   # the public /api path 301-redirects to the ltm-prod-api backend
MAX_BYTES = 2_000_000
TIMEOUT = 30
DEADLINE_SECONDS = 90
ZONE = ZoneInfo("Europe/Budapest")
PARSER_VERSION = 2          # 2: observations also carry the extra lists (no question uses them yet)
QUESTIONS_VERSION = 2
HORIZON_DAYS = 7
WINDOW = 20                 # how many recent observations the baseline and the model history use
PENDING_ALERT_DAYS = 9      # a weekly target that is this overdue and still unresolved is flagged
OBSERVE_FLOOR_DAYS = 60     # ignore observations older than this when scoring
# The lab's model variant runs on OpenRouter, forced here regardless of the global ADAM_PROVIDER.
# The default is a free model, because the OpenRouter account is unfunded (a paid model such as
# amazon/ergo-1.0 returns HTTP 402). Set ADAM_THREATMAP_MODEL_ID to switch models (for example to
# amazon/ergo-1.0 once the account has credit) without a code change.
DEFAULT_MODEL = "nvidia/nemotron-3.5-super-vl:free"
MODEL = os.environ.get("ADAM_THREATMAP_MODEL_ID") or DEFAULT_MODEL
VARIANTS = ("reference", "ergo")
KINDS = {"tm-observations", "tm-forecasts", "tm-requests", "tm-publications", "tm-evaluations"}
BRANCH = "threatmap-lab"

# Version 2 (2026-12-19). Version 1 asked about India, Canada, Australia, Israel and botnets over scanners,
# and in the first six days those answers were almost constant, so the frequency baseline was nearly
# perfect. These questions mix rank and share thresholds that actually flip between days. The category
# counts of the source are percentage shares of the day's attacks.
QUESTIONS = (
    {"id": "attacked_jp_top5", "kind": "top", "code": "JP", "n": 5, "text": "Japán a Top-5 támadott ország között (napi ablak)"},
    {"id": "attacked_il_top5", "kind": "top", "code": "IL", "n": 5, "text": "Izrael a Top-5 támadott ország között (napi ablak)"},
    {"id": "attacked_ca_top3", "kind": "top", "code": "CA", "n": 3, "text": "Kanada a Top-3 támadott ország között (napi ablak)"},
    {"id": "botnets_ge_22", "kind": "share_ge", "key": "botnets", "value": 22,
     "text": "A botnets a napi támadások legalább 22%-a"},
    {"id": "scanners_ge_58", "kind": "share_ge", "key": "scanners", "value": 58,
     "text": "A scanners a napi támadások legalább 58%-a"},
    {"id": "web_ge_19", "kind": "share_ge", "key": "webAttackers", "value": 19,
     "text": "A webAttackers a napi támadások legalább 19%-a"},
)
QUESTION_IDS = tuple(question["id"] for question in QUESTIONS)
RULES = ("A Radware threat map publikus, mintavételezett élő adat: a napi ablak rangsorai és kategória-arányai "
         "folyamatosan változnak. A múltbeli gyakoriság valódi jel (a rangsorok részben tartósak), de a minta "
         "kicsi és zajos, ezért óvatosan térj el a megfigyelt gyakoriságtól.")


class ThreatError(ValueError):
    pass


class ThreatLedger(Ledger):
    def path(self, root, kind, key):
        if kind not in KINDS or not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,150}", key):
            raise ValueError("Invalid threat-map record path")
        return root / "records" / kind / f"{key}.json"


# ---------------------------------------------------------------- source (clean JSON, no key)

class OrgRedirects(HTTPRedirectHandler):
    """Follow a redirect only within the radware.com domain over https (the public /api path
    301-redirects to the backend host); refuse any cross-domain or downgraded redirect."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        parts = urlsplit(newurl)
        host = parts.hostname or ""
        if parts.scheme == "https" and (host == "radware.com" or host.endswith(ORG_SUFFIX)):
            return super().redirect_request(req, fp, code, msg, headers, newurl)
        return None


def fetch_json(path):
    url = f"{SOURCE}/{path}"
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.hostname != SOURCE_HOST:
        raise ThreatError("untrusted_source")
    request = Request(url, headers={"User-Agent": "adam-threatmap/1.0", "Accept": "application/json"})
    deadline = timer.monotonic() + DEADLINE_SECONDS
    body = bytearray()
    with build_opener(OrgRedirects()).open(request, timeout=TIMEOUT) as response:
        while True:
            chunk = response.read(65536)
            if not chunk:
                break
            body += chunk
            if len(body) > MAX_BYTES:
                raise ThreatError("download_too_large")
            if timer.monotonic() > deadline:
                raise ThreatError("download_too_slow")
    try:
        return json.loads(bytes(body).decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        raise ThreatError("bad_json")


def take_snapshot(fetch=fetch_json):
    """A frozen reading of the day-interval metrics the questions depend on."""
    attacked = fetch("top/attacked?interval=day")
    counts = fetch("map/attacks/count?interval=day")
    if not isinstance(attacked, list) or not isinstance(counts, dict):
        raise ThreatError("unexpected_shape")
    ranked = [str(item["name"]) for item in attacked if isinstance(item, dict) and "name" in item]
    clean_counts = {str(key): value for key, value in counts.items() if isinstance(value, (int, float))}
    return {"attacked": ranked, "counts": clean_counts, "extra": take_extra(fetch)}


# Collected for a later question set about surprises (a country entering a top list). Nothing scores
# these yet, and a failure here never costs the day's observation.
EXTRA_LISTS = {"attackers_day": "top/attackers?interval=day", "attacked_hour": "top/attacked?interval=hour",
               "attackers_hour": "top/attackers?interval=hour"}


def take_extra(fetch):
    extra = {}
    for name, path in EXTRA_LISTS.items():
        try:
            rows = fetch(path)
        except Exception:      # a missing side list must not stop the observation
            continue
        if isinstance(rows, list):
            extra[name] = [{"name": str(row["name"]), "value": row.get("value")} for row in rows
                           if isinstance(row, dict) and "name" in row
                           and isinstance(row.get("value"), (int, float)) and not isinstance(row.get("value"), bool)]
    return extra


# ---------------------------------------------------------------- questions and scoring

def resolve(question, snapshot):
    """True/False for a question on a snapshot, or None when the snapshot cannot answer it."""
    if question["kind"] == "top":
        ranked = snapshot.get("attacked") or []
        if len(ranked) < question["n"]:
            return None
        return question["code"] in ranked[:question["n"]]
    if question["kind"] == "share_ge":
        counts = snapshot.get("counts") or {}
        if question["key"] not in counts:
            return None
        return counts[question["key"]] >= question["value"]
    return None


def resolve_all(snapshot):
    return {question["id"]: resolve(question, snapshot) for question in QUESTIONS}


def laplace(yes, total):
    return round((yes + 1) / (total + 2), 6)


def valid_probabilities(values):
    if not isinstance(values, dict):
        return "shape"
    if set(values) != set(QUESTION_IDS):
        return "keys"
    if any(not isinstance(value, (int, float)) or isinstance(value, bool) for value in values.values()):
        return "type"
    if any(not 0.0 <= float(value) <= 1.0 for value in values.values()):
        return "range"
    return None


def score(probabilities, outcomes):
    """Brier per resolved question and the mean, comparing a probability map with the resolved truth."""
    if valid_probabilities(probabilities) is not None:
        raise ThreatError("invalid_score_input")
    briers = {qid: round((float(probabilities[qid]) - int(outcomes[qid])) ** 2, 8)
              for qid in QUESTION_IDS if outcomes.get(qid) is not None}
    resolved = len(briers)
    return {"briers": briers, "brier": round(sum(briers.values()) / resolved, 8) if resolved else None,
            "resolved": resolved}


# ---------------------------------------------------------------- time helpers

def local_today(now):
    return now.astimezone(ZONE).date()


def deadline_utc(target):
    return datetime.combine(target, time(0, 0), ZONE).astimezone(UTC)


def mean(values):
    values = [value for value in values if value is not None]
    return sum(values) / len(values) if values else None


def fmt(value, digits=6, signed=False):
    if value is None:
        return "–"
    return f"{value:+.{digits}f}" if signed else f"{value:.{digits}f}"


def write_if_changed(path, text):
    old = path.read_text(encoding="utf-8") if path.exists() else ""
    if old.rsplit(chr(10), 2)[0] != text.rsplit(chr(10), 2)[0]:
        atomic_text(path, text)


def sha(value):
    return hashlib.sha256(stable_json(value).encode()).hexdigest()


# ---------------------------------------------------------------- observations

def active_observations(ledger):
    records = ledger.records("tm-observations")
    replaced = {record["supersedes"] for record in records if record["supersedes"]}
    return {record["date"]: record for record in records if record["id"] not in replaced}


def observe(ledger, now, snapshot):
    """Store today's snapshot once. A later run on the same day does not overwrite the first reading."""
    today = local_today(now).isoformat()
    existing = active_observations(ledger).get(today)
    if existing is not None:
        return existing["id"], False
    key = f"tm-obs-{today}-{identifier([today, snapshot])[:12]}"
    ledger.put("tm-observations", key, {
        "date": today, "attacked": snapshot["attacked"], "counts": snapshot["counts"],
        "extra": snapshot.get("extra", {}), "outcomes": resolve_all(snapshot), "first_seen_at": timestamp(now), "supersedes": None,
        "parser_version": PARSER_VERSION})
    return key, True


def observations_known_at(ledger, moment):
    visible = [record for record in ledger.records("tm-observations") if instant(record["first_seen_at"]) <= moment]
    replaced = {record["supersedes"] for record in visible if record["supersedes"]}
    return {record["date"]: record for record in visible if record["id"] not in replaced}


def recent_history(observations, before, limit=WINDOW):
    """Per-question outcome lists over the last `limit` observations strictly before `before`."""
    days = sorted(day for day in observations if day < before)[-limit:]
    history = {qid: [] for qid in QUESTION_IDS}
    for day in days:
        for qid, outcome in resolve_all(observations[day]).items():
            if qid in history and outcome is not None:
                history[qid].append(int(outcome))
    return days, history


def input_snapshot(observations, target):
    days, history = recent_history(observations, target.isoformat())
    questions = []
    for question in QUESTIONS:
        outcomes = history[question["id"]]
        questions.append({"id": question["id"], "text": question["text"], "recent_outcomes": outcomes,
                          "frequency": laplace(sum(outcomes), len(outcomes)) if outcomes else 0.5})
    return {"rules": RULES, "target_date": target.isoformat(), "observations_counted": len(days),
            "questions": questions}


def reference_probabilities(snapshot):
    return {question["id"]: question["frequency"] for question in snapshot["questions"]}


# ---------------------------------------------------------------- forecasts

def forecast_key(target, variant):
    return f"tm-{target.isoformat()}-{variant}"


def series_id(variant, model=None):
    if variant == "reference" or not model:
        return "reference"
    return identifier([variant, model["provider"], model["model"], model["output_format"],
                       model["prompt_sha256"], QUESTIONS_VERSION])[:16]


def issue_reference(ledger, now, target, snapshot, run_id=None, input_sha=None):
    key = forecast_key(target, "reference")
    if ledger.get("tm-forecasts", key):
        return key, False
    ledger.put("tm-forecasts", key, {
        "target_date": target.isoformat(), "variant": "reference", "series": "reference", "status": "valid",
        "probabilities": reference_probabilities(snapshot), "reasoning": None, "generated_at": timestamp(now),
        "input_closed_at": timestamp(now), "input_sha256": input_sha, "questions_version": QUESTIONS_VERSION,
        "observations_counted": snapshot["observations_counted"], "workflow_run": run_id})
    return key, True


def model_identity(client, prompts):
    return {"provider": client.provider, "model": client.name, "output_format": client.output_format,
            "prompt_sha256": hashlib.sha256(prompts["threatmap"].encode()).hexdigest(),
            "parameters": {"max_output_tokens": client.settings["max_output_tokens"]}}


def reserve(ledger, now, target, variant, payload, run_id, attempt, identity):
    key = forecast_key(target, variant)
    if ledger.get("tm-requests", key) or ledger.get("tm-forecasts", key):
        return False
    ledger.put("tm-requests", key, {
        "target_date": target.isoformat(), "variant": variant, "reserved_at": timestamp(now),
        "workflow_run": run_id, "attempt": attempt, "input_sha256": sha(payload), "request": payload,
        "request_sha256": sha(payload), "model": identity, "questions_version": QUESTIONS_VERSION})
    return True


def probability_map(answer):
    if not isinstance(answer, dict) or not all(qid in answer for qid in QUESTION_IDS):
        return None
    return {qid: answer[qid] for qid in QUESTION_IDS}


def record_forecast(ledger, now, request, status, probabilities=None, reasoning=None, **extra):
    target = date.fromisoformat(request["target_date"])
    key = forecast_key(target, request["variant"])
    if ledger.get("tm-forecasts", key):
        return key
    identity = request["model"]
    valid = status == "valid"
    ledger.put("tm-forecasts", key, {
        "target_date": request["target_date"], "variant": request["variant"],
        "series": series_id(request["variant"], identity), "status": status,
        "probabilities": probabilities if valid else None, "reasoning": reasoning if valid else None,
        "generated_at": timestamp(now), "input_closed_at": request["reserved_at"],
        "input_sha256": request["input_sha256"], "request_sha256": request["request_sha256"],
        "observations_counted": request["request"]["observations_counted"],
        "workflow_run": request["workflow_run"], "model": identity,
        "questions_version": request.get("questions_version", 1), **extra})
    return key


def call_models(ledger, now, client_factory, run_id, attempt):
    outcomes = {}
    for request in sorted(ledger.records("tm-requests"), key=lambda item: item["id"]):
        if ledger.get("tm-forecasts", request["id"]):
            continue
        if (request["workflow_run"], request["attempt"]) != (run_id, attempt):
            outcomes[request["id"]] = record_forecast(ledger, now, request, "missing", reason="uncertain_outcome")
            continue
        try:
            client = client_factory()
        except Exception as error:
            outcomes[request["id"]] = record_forecast(ledger, now, request, "missing",
                                                      reason=f"configuration:{type(error).__name__}")
            continue
        try:
            value = client.call("threatmap", request["request"])
        except Exception as error:
            status = "invalid" if getattr(client, "response_received", False) else "missing"
            outcomes[request["id"]] = record_forecast(
                ledger, now, request, status, reason=str(error)[:80], usage=getattr(client, "last_usage", None))
            continue
        usage = getattr(client, "last_usage", None)
        probabilities = probability_map(value)
        problem = valid_probabilities(probabilities)
        if problem:
            outcomes[request["id"]] = record_forecast(ledger, now, request, "invalid", reason=problem,
                                                      raw_response=value, usage=usage)
        else:
            reasoning = value.get("reasoning") if isinstance(value, dict) else None
            outcomes[request["id"]] = record_forecast(ledger, now, request, "valid", usage=usage,
                                                      probabilities={qid: round(float(probabilities[qid]), 6)
                                                                     for qid in QUESTION_IDS}, reasoning=reasoning)
    return outcomes


def issue(ledger, now, run_id=None, model=False, phase="all", client_factory=None, prompts=None, attempt=None):
    today = local_today(now)
    target = today + timedelta(days=HORIZON_DAYS)
    summary = {"target": target.isoformat(), "created": [], "skipped": None}
    observations = active_observations(ledger)
    if target.isoformat() in observations:
        summary["skipped"] = "target_already_observed"
        return summary
    snapshot = input_snapshot(observations, target)
    if phase in {"reserve", "all"}:
        key, created = issue_reference(ledger, now, target, snapshot, run_id, sha(snapshot))
        if created:
            summary["created"].append(key)
        if model and prompts is not None and client_factory is not None:
            try:
                identity = model_identity(client_factory(), prompts)
            except Exception as error:
                identity = {"provider": None, "model": None, "output_format": None, "prompt_sha256": None,
                            "parameters": {}, "error": type(error).__name__}
            if reserve(ledger, now, target, "ergo", snapshot, run_id, attempt, identity):
                summary["created"].append("reserved:ergo")
    if phase in {"call", "all"} and model and client_factory is not None:
        outcomes = call_models(ledger, now, client_factory, run_id, attempt)
        summary["created"] += [f"called:{key}" for key in outcomes]
    return summary


# ---------------------------------------------------------------- publication and evaluation

def record_publication(ledger, forecast_ids, commit, pushed_at, run_id=None):
    key = f"tm-pub-{commit[:12]}-{identifier(sorted(forecast_ids))[:8]}"
    if ledger.get("tm-publications", key):
        return key
    ledger.put("tm-publications", key, {
        "commit": commit, "pushed_at": timestamp(pushed_at), "forecast_ids": sorted(forecast_ids),
        "workflow_run": run_id})
    return key


def first_publication(ledger, forecast_id):
    found = [item for item in ledger.records("tm-publications") if forecast_id in item["forecast_ids"]]
    return min(found, key=lambda item: instant(item["pushed_at"]), default=None)


def live_status(forecast, publication):
    deadline = deadline_utc(date.fromisoformat(forecast["target_date"]))
    if publication is None:
        return False, "unverified"
    if instant(forecast["generated_at"]) >= deadline or instant(publication["pushed_at"]) >= deadline:
        return False, "late"
    return True, "ok"


def evaluate(ledger, now):
    created = 0
    observations = active_observations(ledger)
    evaluations = ledger.records("tm-evaluations")
    replaced = {item["supersedes"] for item in evaluations if item["supersedes"]}
    current = {item["forecast_id"]: item for item in evaluations if item["id"] not in replaced}
    for forecast in ledger.records("tm-forecasts"):
        observation = observations.get(forecast["target_date"])
        if forecast["status"] != "valid" or observation is None:
            continue
        if forecast.get("questions_version", 1) != QUESTIONS_VERSION:
            continue   # asked about a retired question set; the keys no longer match
        previous = current.get(forecast["id"])
        if previous and previous["observation_id"] == observation["id"]:
            continue
        publication = first_publication(ledger, forecast["id"])
        live, reason = live_status(forecast, publication)
        key = f"tm-eval-{identifier([forecast['id'], observation['id']])[:20]}"
        if ledger.get("tm-evaluations", key):
            continue
        outcome = score(forecast["probabilities"], resolve_all(observation))
        ledger.put("tm-evaluations", key, {
            "forecast_id": forecast["id"], "observation_id": observation["id"], "date": forecast["target_date"],
            "variant": forecast["variant"], "series": forecast["series"], **outcome,
            "live": live, "live_reason": reason, "publication_id": publication["id"] if publication else None,
            "supersedes": previous["id"] if previous else None, "evaluated_at": timestamp(now)})
        created += 1
    return created


# ---------------------------------------------------------------- report

def report(ledger, now):
    observations = active_observations(ledger)
    forecasts = ledger.records("tm-forecasts")
    evaluations = ledger.records("tm-evaluations")
    replaced = {item["supersedes"] for item in evaluations if item["supersedes"]}
    current = [item for item in evaluations if item["id"] not in replaced]
    today = local_today(now)
    live = [item for item in current if item["live"]]
    lines = ["# ADAM Threat-map labor (Radware)", "",
             "Valódi előrejelzési próba zajos, de nem véletlen adaton: a Radware threat map napi rangsorai részben "
             "tartósak, részben változnak. A referencia minden kérdésre a közelmúlt gyakoriságát (Laplace) adja; a "
             "kérdés az, hogy a modell ezt veri-e. Kisebb Brier a jobb. Nincs fogadás, nincs ajánlás.", "",
             "## Kérdések", ""]
    for question in QUESTIONS:
        lines.append(f"- `{question['id']}`: {question['text']}")
    due = sorted({item["target_date"] for item in forecasts if item["target_date"] <= today.isoformat()})
    lines += ["", "## Működés", "",
              f"- Tárolt megfigyelés: {len(observations)}, esedékes cél: {len(due)}, lezárt élő értékelés: {len(live)}",
              f"- Késői vagy nem igazolt közzététel (nem élő): {sum(not item['live'] for item in current)}",
              f"- Hibás modellválasz: {sum(item['status'] == 'invalid' for item in forecasts)}, "
              f"hiányzó: {sum(item['status'] == 'missing' for item in forecasts)}",
              f"- Kérdéskészlet: {QUESTIONS_VERSION}. verzió; a korábbi verzió becslései nem kerülnek értékelésre "
              f"(visszavont: {sum(item.get('questions_version', 1) != QUESTIONS_VERSION for item in forecasts)})"]
    lines += ["", "## Eredmények (csak élő, időben közzétett becslések)", "",
              "| Változat | Sorozat | Lezárt nap | Átlagos Brier | Megválaszolt kérdés |",
              "| --- | --- | --- | --- | --- |"]
    groups = {}
    for item in live:
        groups.setdefault((item["variant"], item["series"]), []).append(item)
    for (variant, series), rows in sorted(groups.items()):
        lines.append(f"| {variant} | `{series}` | {len(rows)} | {fmt(mean([r['brier'] for r in rows]))} "
                     f"| {sum(r['resolved'] for r in rows)} |")
    if not groups:
        lines.append("| – | – | 0 | – | – |")
    by_date = {}
    for item in live:
        by_date.setdefault(item["date"], {})[item["variant"]] = item
    paired = [(row["reference"], row["ergo"]) for row in by_date.values()
              if "reference" in row and "ergo" in row and row["reference"]["brier"] is not None
              and row["ergo"]["brier"] is not None]
    lines += ["", "## Modell kontra referencia (párosított, élő napok)", ""]
    if paired:
        difference = [ergo["brier"] - ref["brier"] for ref, ergo in paired]
        lines += [f"- Közös napok száma: {len(paired)}",
                  f"- Ergo mínusz referencia átlagos Brier: {fmt(mean(difference), 6, True)} "
                  "(negatív érték a modell javára szól)"]
        if len(paired) < 30:
            lines.append("- 30 közös nap alatt az eredmény csak működési próba, nem következtetés.")
    else:
        lines.append("Még nincs közös, élő nap.")
    stale = sorted(day for day in due if day not in observations
                   and today - date.fromisoformat(day) >= timedelta(days=PENDING_ALERT_DAYS))
    lines += ["", "## Forrás", "",
              f"- Forrás: {SOURCE} (napi ablak), tárolt saját megfigyelésekből lezárva.",
              f"- Lejárt, még lezáratlan cél (nincs megfigyelés a célnapra): {', '.join(stale) if stale else 'nincs'}",
              "", f"Készült: {timestamp(now)}"]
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
    listing = subprocess.run(["git", "ls-tree", "-r", "--name-only", commit, "records/tm-forecasts"], cwd=state,
                             capture_output=True, text=True, timeout=60, check=True).stdout.split()
    return [Path(name).stem for name in listing]


def confirm(ledger, state, commit, now, run_id=None, verify=verify_remote, listing=forecasts_in_commit):
    if not verify(state, commit):
        raise ThreatError("commit_not_on_remote")
    covered = {fid for item in ledger.records("tm-publications") for fid in item["forecast_ids"]}
    fresh = [fid for fid in listing(state, commit) if fid not in covered]
    return record_publication(ledger, fresh, commit, now, run_id) if fresh else None


def client_factory_from_settings():
    """Force Amazon Ergo on OpenRouter, regardless of the global ADAM_PROVIDER, so this lab never
    touches the main pipeline's provider and stays within the model-spend budget."""
    from .model import ModelClient
    settings = read_json(ROOT / "config" / "settings.json")
    prompts = read_json(ROOT / "config" / "prompts.json")
    return (lambda: ModelClient({**settings, "max_calls": 2}, prompts, provider="openrouter", model=MODEL)), prompts


def probe(client_factory, now):
    """One model call with a live snapshot and the threat-map schema. Records nothing."""
    snapshot = take_snapshot()
    payload = input_snapshot({local_today(now).isoformat(): {"date": local_today(now).isoformat(),
                             "attacked": snapshot["attacked"], "counts": snapshot["counts"],
                             "outcomes": resolve_all(snapshot)}}, local_today(now) + timedelta(days=HORIZON_DAYS))
    client = client_factory()
    outcome = {"provider": client.provider, "model": client.name}
    try:
        probabilities = probability_map(client.call("threatmap", payload))
    except Exception as error:
        return {**outcome, "valid": False, "error": str(error)[:80],
                "detail": getattr(client, "last_error_detail", None)}
    problem = valid_probabilities(probabilities)
    return {**outcome, "valid": problem is None, "error": problem, "probabilities": probabilities,
            "usage": getattr(client, "last_usage", None)}


def main():
    parser = argparse.ArgumentParser(description="ADAM Threat-map labor")
    parser.add_argument("command", choices=("run", "report", "confirm", "probe"))
    parser.add_argument("--state", type=Path, default=Path(".adam-threatmap"))
    parser.add_argument("--mode", choices=("observe", "issue"), default="observe")
    parser.add_argument("--phase", choices=("reserve", "call", "all"), default="all")
    parser.add_argument("--model", action="store_true", default=os.environ.get("ADAM_THREATMAP_MODEL") == "true")
    parser.add_argument("--commit")
    parser.add_argument("--now", type=instant)
    args = parser.parse_args()
    now = args.now or datetime.now(UTC)
    ledger = ThreatLedger(args.state)
    run_id, attempt = os.environ.get("GITHUB_RUN_ID", "local"), os.environ.get("GITHUB_RUN_ATTEMPT", "1")
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if args.command == "probe":
        factory, _ = client_factory_from_settings()
        result = probe(factory, now)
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
            snapshot = take_snapshot()
            key, created = observe(ledger, now, snapshot)
            print("observe:", json.dumps({"key": key, "new": created}, ensure_ascii=False))
        except (OSError, ThreatError, ValueError) as error:
            failed = True
            print(f"observe failed: {type(error).__name__}: {error}", file=sys.stderr)
        print("evaluations:", evaluate(ledger, now))
        if args.mode == "issue":
            factory, prompts = (None, None)
            if args.model:
                factory, prompts = client_factory_from_settings()
            print("issue:", json.dumps(issue(ledger, now, run_id, args.model, args.phase, factory, prompts, attempt),
                                        ensure_ascii=False))
            print("evaluations:", evaluate(ledger, now))
    text = report(ledger, now)
    args.state.mkdir(parents=True, exist_ok=True)
    write_if_changed(args.state / "README.md", text)
    if args.command == "report":
        print(text, end="")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
