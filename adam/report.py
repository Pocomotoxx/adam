from html import escape

from .core import TOPICS, atomic_text
from .evaluation import current_evaluations, scorecard


def text(value):
    escaped = escape(str(value), quote=False)
    for character in ("\\", "[", "]", "*", "_", "\x60", "|"):
        escaped = escaped.replace(character, f"\\{character}")
    return escaped.replace("\n", " ")


def report(ledger):
    checks = sorted(ledger.records("self-checks"), key=lambda item: (item["slot"], item["mode"]))
    analyses = sorted(ledger.records("analyses"), key=lambda item: item["slot"], reverse=True)
    forecasts = sorted(ledger.records("forecasts"), key=lambda item: item["issued_at"], reverse=True)
    evaluations = current_evaluations(ledger)
    reviews = sorted(ledger.records("reviews"), key=lambda item: item["created_at"], reverse=True)
    lines = ["# ADAM napló", ""]
    if checks:
        latest = checks[-1]
        lines += ["## Ki vagyok én?", "", text(latest["answer"]), "",
                  f"{latest['slot']} UTC · [Önellenőrzés](records/self-checks/{latest['id']}.json)", ""]
    datasets = sorted(ledger.records("datasets"), key=lambda item: (item["handle"], item["version"]))
    if datasets:
        lines += ["## Ellenőrzött Kaggle-adatkészletek", ""]
        for item in datasets:
            first = min(series["first_year"] for series in item["statistics"])
            last = max(series["last_year"] for series in item["statistics"])
            lines.append(f"- {text(item['handle'])} · v{item['version']} · {first}–{last} · "
                         f"{len(item['statistics'])} idősor "
                         f"[Ellenőrzési jegyzőkönyv](records/datasets/{item['id']}.json)")
        lines.append("")
    lines += ["## Következtetések", ""]
    for item in analyses[:8]:
        lines.append(f"- **{TOPICS[item['topic']]}** · {text(item['conclusion'])} "
                     f"[Részletek](records/analyses/{item['id']}.json)")
    lines += ["", "## Előrejelzések", ""]
    open_forecasts = [item for item in forecasts if any(
        evaluations.get((item["id"], int(day)), {}).get("outcome") not in {"yes", "no"}
        for day in item["probabilities"])]
    for item in open_forecasts[:20]:
        event = item["event"]
        probabilities = " · ".join(f"{day} nap {item['probabilities'][day]:.0%}"
                                   for day in ("3", "5", "10", "20"))
        lines.append(f"- {text(event['subject'])} · {probabilities} "
                     f"[Részletek](records/forecasts/{item['id']}.json)")
    lines += ["", "## Kiértékelés", "", "| Téma | Időtáv | Igazolt / ellenőrzött | Brier | Alapérték |",
              "| --- | --- | --- | --- | --- |"]
    for (topic, day), group in scorecard(ledger).items():
        actual = group["brier"] if group["scored"] else "–"
        base = group["baseline"] if group["scored"] else "–"
        lines.append(f"| {TOPICS[topic]} | {day} nap | {group['scored']} / {group['due_checked']} "
                     f"| {actual} | {base} |")
    lines += ["", "## Hibaanalízis", ""]
    for item in reviews[:6]:
        lines.append(f"- {text(item['finding'])} [Részletek](records/reviews/{item['id']}.json)")
    return "\n".join(lines) + "\n"


def write_report(ledger):
    atomic_text(ledger.output / "README.md", report(ledger))
