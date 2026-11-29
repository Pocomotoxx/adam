"""Propose training examples from scored forecasts.

Nothing here changes how ADAM learns. The proposer only drafts new entries for
reviews/examples.json; a person has to approve and merge them. It never calls a model:
lessons are factual summaries of the scored forecast, plus the error analyst's
suggestion when one exists. The result must pass the same checks the pipeline applies.
"""
from collections import defaultdict

from .core import instant
from .evaluation import current_evaluations
from .learning import verified_cases
from .model import public_text

LIMIT = 1200
HOLDOUT_SHARE = 0.3
MIN_HOLDOUT = 3
MAX_ENTRIES = 40
OUTCOME = {"yes": "bekövetkezett", "no": "nem következett be"}


def clip(text, limit=LIMIT):
    text = " ".join(text.split())
    return text if len(text) <= limit else text[:limit - 1].rstrip() + "…"


def lesson(forecast, item, reviews):
    event = forecast["event"]
    day = item["horizon_days"]
    better = item["brier"] < item["baseline_brier"]
    text = (f"Korábbi előrejelzés ({event['source_id']} forrás): a(z) {event['subject']} és a(z) {event['marker']} "
            f"együttes megjelenése {day} napon belül. Adott valószínűség {forecast['probabilities'][str(day)]:.0%}, "
            f"a kimenet: {OUTCOME[item['outcome']]}. Brier {item['brier']:.3f}, alapérték "
            f"{item['baseline_brier']:.3f}, ez {'jobb' if better else 'nem jobb'} az alapértéknél.")
    notes = [review["suggestion"] for review in reviews if item["id"] in review["evaluation_ids"]]
    if notes:
        text += " Hibaanalízis javaslata: " + notes[0]
    return clip(text)


def snapshot(ledger, forecast):
    analysis = ledger.get("analyses", forecast["analysis_id"])
    if not analysis:
        return None
    sources = []
    for key in forecast["evidence_ids"]:
        observation = ledger.get("observations", key)
        if observation:
            published = (observation.get("published_through") or "dátum nélkül")[:10]
            sources.append(f"{observation['source_id']} ({published})")
    event = forecast["event"]
    return clip(f"A kiadáskor ismert elemzés: {analysis['conclusion']} Bizonytalanság: {analysis['uncertainty']} "
                f"Hivatkozott közlések: {', '.join(sources) or 'nincs'}. "
                f"Vizsgált esemény: {event['subject']} ({event['marker']}).")


def partition(ordered, issued, last_check, cutoff, start, share, minimum):
    """Split forecast groups into prompt and holdout so that every prompt outcome is
    checked before the first holdout forecast was issued."""
    prompt, holdout, skipped, waiting = [], [], [], []

    def split(boundary):
        for rows in ordered:
            if issued(rows) >= boundary:
                holdout.append(rows)
            elif last_check(rows) < boundary:
                prompt.append(rows)
            else:
                skipped.append(rows)

    if start is not None:
        split(start)
    elif cutoff is None:
        count = round(len(ordered) * share)
        if count >= minimum:
            split(issued(ordered[-count]))
        else:
            prompt = list(ordered)
    else:
        prompt = [rows for rows in ordered if issued(rows) <= cutoff]
        newest = max([cutoff] + [last_check(rows) for rows in prompt])
        skipped = [rows for rows in ordered if cutoff < issued(rows) <= newest]
        late = [rows for rows in ordered if issued(rows) > newest]
        if len(late) >= minimum:
            holdout = late
        else:
            waiting = late
    return prompt, holdout, skipped, waiting


def propose(ledger, existing, share=HOLDOUT_SHARE, minimum_holdout=MIN_HOLDOUT, limit=MAX_ENTRIES):
    cases = verified_cases(ledger, existing)
    covered = {entry["evaluation_id"] for entry in existing}
    cutoff = max((instant(item["checked_at"]) for _, item, example in cases
                  if example["purpose"] == "prompt"), default=None)
    start = min((instant(forecast["issued_at"]) for forecast, _, example in cases
                 if example["purpose"] == "holdout"), default=None)
    reviews = ledger.records("reviews")
    groups = defaultdict(list)
    for item in current_evaluations(ledger).values():
        if item["outcome"] in {"yes", "no"} and item["brier"] is not None and item["id"] not in covered:
            forecast = ledger.get("forecasts", item["forecast_id"])
            if forecast:
                groups[forecast["id"]].append((forecast, item))

    def issued(rows):
        return instant(rows[0][0]["issued_at"])

    def last_check(rows):
        return max(instant(item["checked_at"]) for _, item in rows)

    ordered = sorted(groups.values(), key=lambda rows: (issued(rows), rows[0][0]["id"]))
    prompt, holdout, skipped, waiting = partition(
        ordered, issued, last_check, cutoff, start, share, minimum_holdout)
    entries = []
    for purpose, rows_list in (("prompt", prompt), ("holdout", holdout)):
        for rows in rows_list:
            forecast = rows[0][0]
            text = snapshot(ledger, forecast) if purpose == "holdout" else None
            if purpose == "holdout" and not text:
                skipped.append(rows)
                continue
            for _, item in sorted(rows, key=lambda row: row[1]["horizon_days"]):
                if len(entries) >= limit:
                    break
                field = "lesson" if purpose == "prompt" else "evidence_at_issue"
                value = text or lesson(forecast, item, reviews)
                try:
                    public_text(value, LIMIT)
                except ValueError:
                    continue
                entries.append({"evaluation_id": item["id"], "topic": forecast["topic"],
                                "purpose": purpose, field: value})
    verified_cases(ledger, list(existing) + entries)
    return {"entries": entries, "skipped_forecasts": len(skipped), "waiting_forecasts": len(waiting),
            "prompt": sum(entry["purpose"] == "prompt" for entry in entries),
            "holdout": sum(entry["purpose"] == "holdout" for entry in entries)}


def render(result):
    entries = result["entries"]
    if not entries:
        return ("Nincs új példajavaslat. "
                f"Várakozó előrejelzés: {result['waiting_forecasts']}, kihagyott: {result['skipped_forecasts']}.\n")
    lines = ["# Javasolt új példák", "",
             f"Az ADAM {len(entries)} új bejegyzést javasol a `reviews/examples.json` fájlhoz "
             f"({result['prompt']} `prompt`, {result['holdout']} `holdout`). A javaslat modellhívás nélkül, "
             "a pontozott előrejelzésekből készült. A merge előtt kérlek nézd át.", "",
             "## Átnézési lista", "",
             "- Pontos és tényszerű a szöveg? Nincs benne félrevezető általánosítás?",
             "- A `prompt` bejegyzés tanulsága valóban hasznos a jövőbeli előrejelzéshez?",
             "- A `holdout` bejegyzés nem árulja el a kimenetet?",
             "- Egy rossz példa csak egy sor törlésével kivehető a PR-ből.", "", "## Bejegyzések", ""]
    for entry in entries:
        text = entry.get("lesson") or entry["evidence_at_issue"]
        lines.append(f"- **{entry['purpose']}** · {entry['topic']} · `{entry['evaluation_id'][:12]}`: {clip(text, 280)}")
    lines += ["", f"Várakozó előrejelzés: {result['waiting_forecasts']}, kihagyott: {result['skipped_forecasts']}."]
    return "\n".join(lines) + "\n"
