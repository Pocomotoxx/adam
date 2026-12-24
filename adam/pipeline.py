from datetime import date, timedelta

from .core import HORIZONS, ROLES, TOPICS, daily_slot, identifier, instant, timestamp
from .datasets import collect_datasets, context_for_topic
from .epoch import baseline_context, publish_baseline
from .evaluation import (
    baselines,
    capture_matches,
    current_evaluations,
    evaluate,
    normalize,
    title_contains,
)
from .claims import HEX_ID
from .claims import check as check_claims
from .digest import build as build_digest
from .digest import previous_snapshot
from .feeds import fetch, govuk_publication, public_observation, read_sources
from .learning import verified_cases
from .mind import MindError, run_mind
from .model import ModelError, probabilities, public_text

AUTO_REVIEW_DAYS = 7
CONTEXT_ENTRIES = 8
# The model is asked for at most 800 characters but often runs somewhat over; the two analysis
# fields therefore accept a little more than other texts.
ANALYSIS_LIMIT = 1200
SUBJECT_WORDS = 6
# Version of the rules the code itself applies (what gets accepted, what counts as support). Raise it
# whenever such a rule changes, so records made under different rules are not compared blindly.
# Records without the field predate version 2. Version 4: the baseline looks at the subject and the
# marker together, no longer at the marker alone.
RULES_VERSION = "4"
PRESS_MAX_AGE_DAYS = 7


def newest_first(entry):
    # Several gov.uk sources publish no date, so ordering by published_from alone would fall back
    # to the id (not recency). Use the feed's update time, then when we first saw it, as a stand-in.
    stamp = entry["published_from"] or entry.get("updated_at") or entry["observed_at"]
    return (stamp or "", entry["id"])


def fair_recent(candidates, limit=CONTEXT_ENTRIES):
    """The newest entries, taken in turns from every source so a prolific one cannot crowd out the rest."""
    queues = {}
    for entry in sorted(candidates, key=newest_first, reverse=True):
        queues.setdefault(entry["source_id"], []).append(entry)
    chosen = []
    while queues and len(chosen) < limit:
        for source in list(queues):
            if len(chosen) == limit:
                break
            chosen.append(queues[source].pop(0))
            if not queues[source]:
                del queues[source]
    return sorted(chosen, key=newest_first, reverse=True)


def prior_context(prior):
    """What the model sees of earlier analyses: their text only. Their evidence cannot be cited
    now, and their stored digest would only repeat what the new input already carries."""
    return [{"slot": item["slot"],
             "conclusion": HEX_ID.sub("(korábbi hivatkozás)", item["conclusion"]),
             "uncertainty": HEX_ID.sub("(korábbi hivatkozás)", item["uncertainty"])} for item in prior]


def fresh_enough(entry, source, now):
    """Press feeds can list years-old articles, so only recently published ones count."""
    if not source.get("press"):
        return True
    published = entry["published_from"]
    return bool(published) and instant(published) >= now - timedelta(days=PRESS_MAX_AGE_DAYS)


def evidence_ids(values, permitted):
    result = list(dict.fromkeys(values))
    # Report only counts and id lengths, never the model's text.
    if not result:
        raise ValueError("Unknown or missing evidence (empty list)")
    unknown = [key for key in result if key not in permitted]
    if unknown:
        lengths = sorted({len(str(key)) for key in unknown})
        raise ValueError(f"Unknown or missing evidence ({len(unknown)} of {len(result)} ids unknown, "
                         f"{len(permitted)} permitted, unknown id lengths {lengths})")
    return result


def side_note(text):
    """A diagnostic text kept next to a result. Unfit for publication means left out, never a failure."""
    try:
        return public_text(text, ANALYSIS_LIMIT)
    except ValueError:
        return None


def feed_coverage(entries, status):
    """Per source, whether its feed was read and the published-time span of the items seen now.
    Stored each collection so that a forecast window can later be shown to have been observed
    without a gap (see evaluation.window_covered)."""
    coverage = {}
    for source_id, state in status.items():
        items = [entry for entry in entries.values() if entry["source_id"] == source_id]
        dated = sorted(entry["published_from"] for entry in items if entry["published_from"])
        coverage[source_id] = {"ok": state.get("state") == "ok", "items": len(items),
                               "from": dated[0] if dated else None,
                               "through": dated[-1] if dated else None}
    return coverage


def active_forecasts(ledger, now):
    evaluations = current_evaluations(ledger)
    return [
        forecast for forecast in ledger.records("forecasts")
        if any(instant(forecast["deadlines"][str(day)]) + timedelta(days=AUTO_REVIEW_DAYS) >= now
               and evaluations.get((forecast["id"], day), {}).get("outcome") not in {"yes", "no", "void"}
               for day in HORIZONS)
    ]


def needs_analysis(ledger, slot):
    return any(not ledger.get("analyses", f"{slot}-{topic}") for topic in TOPICS)


class Pipeline:
    def __init__(self, ledger, settings, prompts, model, decisions, loader=fetch, clock=None):
        self.ledger = ledger
        self.settings = settings
        self.prompts = prompts
        self.model = model
        self.decisions = decisions
        self.loader = loader
        self.clock = clock
        self.sources = {source["id"]: source for source in settings["sources"]}
        self.datasets = settings.get("datasets", [])
        self.epoch_ai_baseline = settings.get("epoch_ai_baseline")

    def collect(self, now):
        collect_datasets(self.ledger, self.datasets, now)
        publish_baseline(self.ledger, self.epoch_ai_baseline, now)
        if self.settings.get("mind_archives"):
            try:
                run_mind(self.ledger, *self.settings["mind_archives"], now)
            except MindError as error:
                print(f"MIND mérés függőben: {error}")
        slot = daily_slot(now)
        active = active_forecasts(self.ledger, now)
        if self.ledger.get("collections", slot) and not (needs_analysis(self.ledger, slot) or active):
            return
        entries, status = read_sources(self.sources.values(), now, self.loader)
        new_ids = []
        for key, entry in sorted(entries.items()):
            if not self.ledger.get("observations", key):
                new_ids.append(key)
                source = self.sources.get(entry["source_id"], {})
                markers = [marker for marker in source.get("markers", [])
                           if title_contains(entry["title"], marker)]
                self.ledger.put("observations", key, public_observation(entry, markers))
        capture_matches(self.ledger, entries, active, now, govuk_publication)
        if not self.ledger.get("collections", slot):
            self.ledger.put("collections", slot, {
                "collected_at": timestamp(now), "source_status": status, "observation_ids": new_ids,
                "coverage": feed_coverage(entries, status),
            })

    def evaluate(self, now, entries=None, status=None):
        if entries is None:
            entries, status = read_sources(self.sources.values(), now, self.loader)
        evaluate(self.ledger, entries, status, self.settings, self.decisions, now, govuk_publication)

    def self_check(self, now, status=None):
        slot = daily_slot(now)
        if self.ledger.get("self-checks", f"{slot}-model"):
            return
        past_slots = sorted({item["slot"] for item in self.ledger.records("self-checks")
                             if item["slot"] < slot})
        collection = self.ledger.get("collections", slot)
        evaluated = current_evaluations(self.ledger, now)
        forecasts = self.ledger.records("forecasts")
        measured = [item for item in self.ledger.records("lm-evaluations") if
                    item["backend"] == self.model.provider and item["model"] == self.model.name
                    and item.get("output_format", "json_schema") == self.model.output_format
                    and instant(item["started_at"]) <= now]
        latest_measurement = max(measured, key=lambda item: item["started_at"], default=None)
        due = [(item["id"], day) for item in forecasts for day in HORIZONS
               if instant(item["deadlines"][str(day)]) <= now]
        scoreable = sum(evaluated.get(key, {}).get("outcome") in {"yes", "no"} for key in due)
        state = {
            "question": "Ki vagyok én?",
            "mission": self.settings["mission"],
            "roles": ROLES,
            "settings_version": self.settings["version"],
            "prompt_version": self.prompts["version"],
            "rules_version": RULES_VERSION,
            "model": self.model.name, "model_provider": self.model.provider,
            "source_status": status or (collection["source_status"] if collection else {}),
            "due_without_verdict": len(due) - scoreable,
            "overdue_unchecked": sum(key not in evaluated for key in due),
            "validated_kaggle_datasets": sum(
                self.ledger.get("datasets", identifier(spec)) is not None for spec in self.datasets
            ),
            "epoch_ai_baseline_available": bool(baseline_context(self.ledger, self.epoch_ai_baseline, now)),
            "last_model_benchmark": {key: latest_measurement[key]
                                     for key in ("model", "exact_match", "samples", "started_at")}
            if latest_measurement else None,
            "recent_errors": [item["finding"] for item in sorted(
                (item for item in self.ledger.records("reviews") if instant(item["created_at"]) <= now),
                key=lambda item: item["created_at"], reverse=True,
            )[:3]],
            "missed_daily_slots": max(0, (date.fromisoformat(slot) -
                                          date.fromisoformat(past_slots[-1])).days - 1) if past_slots else 0,
        }
        try:
            answer = public_text(self.model.call("self_check", state)["answer"], 1300)
            mode, error = "model", None
        except (ValueError, ModelError) as failure:
            mode, error = "fallback", str(failure)
            unavailable = sum(item["state"] == "error" for item in state["source_status"].values())
            answer = (f"Az ADAM vagyok. {state['mission']} "
                      f"Szabályverzióm {state['settings_version']}, promptverzióm {state['prompt_version']}. "
                      f"{unavailable} forrásnál van hiba, {state['due_without_verdict']} esedékes "
                      "értékeléshez hiányzik igazolt kimenet. Modellválasz pótlásra vár.")
        key = f"{slot}-{mode}"
        if not self.ledger.get("self-checks", key):
            self.ledger.put("self-checks", key, {
                **state, "roles": list(ROLES), "slot": slot, "completed_at": timestamp(now),
                "mode": mode, "answer": answer, "model_issue": error,
            })

    def analyze(self, now):
        slot = daily_slot(now)
        recent_slots = [
            item["id"] for item in self.ledger.records("collections")
            if item["id"] <= slot and (date.fromisoformat(slot) - date.fromisoformat(item["id"])).days <= 2
            and needs_analysis(self.ledger, item["id"])
        ]
        feeds_needed = recent_slots or active_forecasts(self.ledger, now)
        entries, status = read_sources(self.sources.values(), now, self.loader) if feeds_needed else ({}, {})
        entries = {key: entry for key, entry in entries.items() if self.ledger.get("observations", key)}
        self.evaluate(now, entries, status)
        self.self_check(now, status)
        self.review_scores(now)
        for pending in sorted(recent_slots, reverse=True):
            for topic in TOPICS:
                self.analyze_topic(pending, topic, now, entries, status)

    def analyze_topic(self, slot, topic, now, entries, status):
        key = f"{slot}-{topic}"
        if self.ledger.get("analyses", key):
            return
        topic_sources = [source for source in self.sources.values() if source["topic"] == topic]
        feeds_available = any(status.get(source["id"], {}).get("state") == "ok" for source in topic_sources)
        kaggle = list(context_for_topic(self.ledger, self.datasets, topic, now))
        epoch = baseline_context(self.ledger, self.epoch_ai_baseline, now) if topic == "ai" else None
        data = {entry["id"]: entry for entry in kaggle}
        if epoch:
            data[epoch["id"]] = epoch
        recent = fair_recent(
            entry for entry in entries.values() if entry["topic"] == topic and
            self.ledger.get("observations", entry["id"])["observed_at"] >= timestamp(now - timedelta(days=2))
            and fresh_enough(entry, self.sources.get(entry["source_id"], {}), now))
        prior = sorted((item for item in self.ledger.records("analyses") if item["topic"] == topic),
                       key=lambda item: item["analyzed_at"], reverse=True)[:3]
        used = {key for item in prior for key in item["evidence_ids"]}
        new_entries = [entry for entry in recent if entry["id"] not in used]
        known_datasets = {key for item in prior for key in item.get("dataset_ids", [])}
        if not feeds_available and not (data.keys() - known_datasets):
            return
        # The Kaggle series are static, so repeating them in every analysis just restates the same
        # numbers daily. Feed them to the model when they are new, otherwise at most once a week.
        kaggle_ids = {item["id"] for item in kaggle}
        shown_recently = any(item.get("kaggle_shown") and instant(item["analyzed_at"]) >= now - timedelta(days=7)
                             for item in prior)
        include_kaggle = bool(kaggle_ids) and (bool(kaggle_ids - known_datasets) or not shown_recently)
        record = {"slot": slot, "topic": topic, "analyzed_at": timestamp(now), "evidence_ids": [],
                  "model": self.model.name, "model_provider": self.model.provider,
                  "prompt_version": self.prompts["version"], "rules_version": RULES_VERSION}
        if not new_entries and not (data.keys() - known_datasets):
            self.ledger.put("analyses", key, {
                **record, "conclusion": "Nincs új, elemezhető megfigyelés.",
                "uncertainty": "Az értékelés az elérhető hírfolyamokra korlátozódik.",
                "forecast_status": "no_new_evidence", "dataset_ids": list(data),
            })
            return
        recent_ids = {entry["id"] for entry in recent}
        allowed = recent_ids | data.keys()
        digest = build_digest(kaggle if include_kaggle else [], epoch,
                              previous_snapshot(self.ledger, epoch["snapshot_date"]) if epoch else None)
        context = {"topic": TOPICS[topic], "observations": recent, "prior_analyses": prior_context(prior),
                   "historical_kaggle_statistics": kaggle if include_kaggle else [], "epoch_ai_baseline": epoch,
                   **({"deterministic_changes": digest} if digest else {}),
                   "as_of": timestamp(now), "source_status": {
                       source["id"]: status.get(source["id"], {}) for source in topic_sources}}
        try:
            analysis = self.model.call("analyst", context)
            references = evidence_ids(analysis["evidence_ids"], allowed)
            conclusion = public_text(analysis["conclusion"], ANALYSIS_LIMIT)
            uncertainty = public_text(analysis["uncertainty"], ANALYSIS_LIMIT)
            claim_check = self.claim_check([conclusion, uncertainty], context, allowed)
            forecast_status = "historical_only"
            abstain_reason = None
            if new_entries:
                result = self.model.call("forecaster", {
                    **context, "analysis": {**analysis, "evidence_ids": references},
                    "sources": [{"id": source["id"], "markers": source["markers"]}
                                    for source in topic_sources if source["markers"]],
                    "verified_examples": self.examples(topic),
                })
                forecast_status = self.issue_forecast(
                    result, topic, now, entries, recent_ids, data, key,
                    claim_context={**context, "analysis": analysis})
                if result["abstain"]:
                    abstain_reason = side_note(result["rationale"])
        except (ValueError, ModelError) as failure:
            print(f"Analysis pending for {key}: {failure}")
            return
        self.ledger.put("analyses", key, {
            **record, "conclusion": conclusion, "uncertainty": uncertainty, "evidence_ids": references,
            "forecast_status": forecast_status, "dataset_ids": list(data), "claim_check": claim_check,
            **({"deterministic_changes": digest} if digest else {}),
            **({"abstain_reason": abstain_reason} if abstain_reason else {}),
            **({"kaggle_shown": True} if include_kaggle else {}),
        })

    def claim_check(self, texts, context, known_ids):
        """Deterministic number and identifier check. It reports by default and only
        rejects the text when settings["claim_check"] is "reject"."""
        try:
            result = check_claims(texts, context, known_ids)
        except (ArithmeticError, ValueError, TypeError):
            # A fault in this side check must never stop an analysis.
            return {"checked": 0, "unsupported": [], "unsupported_count": 0, "unknown_ids": 0,
                    "error": "check_failed"}
        if self.settings.get("claim_check") == "reject" and (result["unsupported_count"] or result["unknown_ids"]):
            raise ValueError(f"Unsupported claims in model text ({result['unsupported_count']} numbers, "
                             f"{result['unknown_ids']} identifiers)")
        return result

    def open_forecast_for(self, signature, now):
        """True when a forecast for the same event still has an unresolved horizon, so a second
        one must wait. Once every horizon is scored the event may be forecast again."""
        evaluations = current_evaluations(self.ledger, now)
        for forecast in self.ledger.records("forecasts"):
            event = forecast["event"]
            if [event["source_id"], normalize(event["subject"]), event["marker"]] == signature and any(
                    evaluations.get((forecast["id"], day), {}).get("outcome") not in {"yes", "no", "void"}
                    for day in HORIZONS):
                return True
        return False

    def issue_forecast(self, result, topic, now, entries, recent_ids, data, analysis_id, claim_context=None):
        if result["abstain"]:
            return "abstained"
        source = self.sources.get(result["source_id"])
        subject = public_text(result["subject"], 90)
        marker = result["marker"]
        if (not source or source["topic"] != topic or marker not in source["markers"]
                or len(normalize(subject)) < 5 or normalize(marker) in normalize(subject)):
            return "invalid_event"
        event = {"source_id": source["id"], "subject": subject, "marker": marker}
        # The key carries the analysis slot, so a recurring event (a regular publication) can be
        # forecast again once the previous forecast for it has closed. A matching title already in
        # the feed no longer blocks issuance: only a title published after issuance resolves it.
        signature = [source["id"], normalize(subject), marker]
        key = identifier([*signature, analysis_id])
        if self.ledger.get("forecasts", key):
            return "duplicate"
        if self.open_forecast_for(signature, now):
            return "duplicate_open"
        refs = evidence_ids(result["evidence_ids"], recent_ids | data.keys())
        official = {key for key in recent_ids if not self.sources.get(entries[key]["source_id"], {}).get("press")}
        if not official.intersection(refs):
            return "missing_feed_evidence"
        # The outcome is decided by finding the subject in a later title, so it has to be wording this
        # source really uses: a translated or descriptive subject could never come true.
        if len(normalize(subject).split()) > SUBJECT_WORDS or not any(
                entry["source_id"] == source["id"] and title_contains(entry["title"], subject)
                for entry in entries.values()):
            return "unmatchable_subject"
        rationale = public_text(result["rationale"])
        counterargument = public_text(result["counterargument"])
        claim_check = (self.claim_check([rationale, counterargument], claim_context, recent_ids | data.keys())
                       if claim_context is not None else None)
        likelihoods = probabilities(result["probabilities"])
        verdict = self.model.call("critic", {
            "event": event, "probabilities": likelihoods, "rationale": rationale,
            "counterargument": counterargument, "evidence": [entries[ref] for ref in refs if ref in recent_ids],
            "historical_datasets": [data[ref] for ref in refs if ref in data],
            "as_of": timestamp(now), "last_deadline": timestamp(now + timedelta(days=max(HORIZONS))),
        })
        if not verdict["accept"]:
            return "critic_rejected"
        issued = self.clock() if self.clock else now
        self.ledger.put("forecasts", key, {
            "topic": topic, "analysis_id": analysis_id, "event": event, "resolution_hosts": source["hosts"],
            "issued_at": timestamp(issued), "deadlines": {
                str(day): timestamp(issued + timedelta(days=day)) for day in HORIZONS},
            "probabilities": likelihoods, "baseline": baselines(self.ledger, topic, event, issued),
            "evidence_ids": refs, "rationale": rationale, "counterargument": counterargument,
            **({"claim_check": claim_check} if claim_check is not None else {}),
            "critic": public_text(verdict["reason"]), "model": self.model.name,
            "model_provider": self.model.provider,
            "prompt_version": self.prompts["version"], "settings_version": self.settings["version"],
            "rules_version": RULES_VERSION,
        })
        return key

    def review_scores(self, now):
        covered = {key for item in self.ledger.records("reviews") for key in item["evaluation_ids"]}
        current = sorted(current_evaluations(self.ledger).values(), key=lambda item: item["checked_at"])
        pending = [item for item in current if item["brier"] is not None and item["id"] not in covered][:5]
        if not pending:
            return
        allowed = {item["id"] for item in pending}
        context = [{"evaluation": item, "forecast": self.ledger.get("forecasts", item["forecast_id"])}
                   for item in pending]
        try:
            result = self.model.call("reviewer", context)
            key = identifier(sorted(allowed))
            refs = evidence_ids(result["evaluation_ids"], allowed)
            if set(refs) != allowed:
                raise ValueError("Review must address every evaluation in its batch")
            self.ledger.put("reviews", key, {
                "created_at": timestamp(now), "evaluation_ids": refs, "model": self.model.name,
                "model_provider": self.model.provider,
                "prompt_version": self.prompts["version"], "finding": public_text(result["finding"]),
                "possible_cause": public_text(result["possible_cause"]),
                "suggestion": public_text(result["suggestion"]),
            })
        except (ValueError, ModelError) as failure:
            print(f"Hibaanalízis pótlásra vár: {failure}")

    def examples(self, topic):
        cases = verified_cases(self.ledger, self.settings.get("examples", []))
        matching = [(evaluation, example) for _, evaluation, example in cases
                    if example["topic"] == topic and example["purpose"] == "prompt"]
        matching.sort(key=lambda row: row[0]["checked_at"])
        return [{"horizon_days": evaluation["horizon_days"], "outcome": evaluation["outcome"],
                 "lesson": example["lesson"]} for evaluation, example in matching[-3:]]
