from html import escape

from .core import SELF_CHECK_QUESTIONS, TOPICS, atomic_text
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
        lines += ["## Napi önellenőrzés", ""]
        for key, question in SELF_CHECK_QUESTIONS.items():
            if key in latest:
                lines += [f"### {question}", "", text(latest[key]), ""]
        lines += [f"{latest['slot']} UTC · [Önellenőrzés](records/self-checks/{latest['id']}.json)", ""]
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
    baselines = ledger.records("ai-baselines")
    if baselines:
        item = max(baselines, key=lambda row: (row["snapshot_date"], row["validated_at"]))
        lines += [
            "## Epoch AI modelladatok", "",
            (f"{item['distinct_records_across_files']} különálló modellrekord a négy CSV-ben. "
             f"A történeti pillanatkép dátuma {item['snapshot_date']}. "
             f"[Összesítés](records/ai-baselines/{item['id']}.json)"),
            "", "| Epoch AI kategória | Rekord | Legutolsó közlési dátum |", "| --- | --- | --- |",
        ]
        for label, name in (("all", "Teljes tábla"), ("notable", "Figyelemre méltó"),
                            ("frontier", "Élvonalbeli"), ("large_scale", "Nagy léptékű")):
            stats = item["cohorts"][label]
            lines.append(f"| {name} | {stats['models']} | {stats['last_publication_date'] or '–'} |")
        lines += [
            "", ("[Epoch AI, Data on AI models](https://epoch.ai/data/ai-models) · "
                 "[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)"), "",
        ]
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
    lm_runs = sorted(ledger.records("lm-evaluations"), key=lambda item: item["started_at"], reverse=True)
    if lm_runs:
        lines += ["", "## Nyelvi modell értékelése", ""]
        for item in lm_runs[:5]:
            if item["backend"] == "smoke":
                summary = f"Technikai próbafutás · {item['samples']} feldolgozott eset"
            else:
                summary = (f"{text(item['backend'])} · {text(item['model'])} · {item['exact_match']:.1%} pontos egyezés "
                           f"· {item['samples']} eset")
            lines.append(f"- {summary} · lm-eval {text(item['harness_version'])} "
                         f"[Eredmény](records/lm-evaluations/{item['id']}.json)")
    experiments = {}
    for item in sorted(ledger.records("forecast-experiments"), key=lambda entry: entry["started_at"]):
        experiments[item["experiment"]] = item
    if experiments:
        lines += ["", "## Előrejelzési kísérletek", ""]
        for mode, label in (("lightning", "Nemotron Lightning"), ("memory", "Naplómemória"),
                            ("memory-tfidf", "TF-IDF naplómemória"),
                            ("pair", "Két jelölt ellenőrzése")):
            if item := experiments.get(mode):
                status = {"no_holdout": "minta hiányzik", "missing_api_key": "API-kulcs hiányzik",
                          "partial": "modellhibák a mérés során", "complete": "futtatás befejezve"}
                lines.append(f"- {label} · {status[item['state']]} · {item['events']} esemény · "
                             f"{item.get('api_calls', {}).get('total', 0)} API-hívás "
                             f"[Eredmény](records/forecast-experiments/{item['id']}.json)")
    memory_runs = ledger.records("memory-evaluations")
    if memory_runs:
        item = max(memory_runs, key=lambda row: (row["checked_at"], row["id"]))
        lines += ["", "## Naplómemória keresési mérése", "",
                  (f"{item['evaluated_queries']} pontozott és {len(item['skipped'])} kihagyott keresés · "
                   f"[Eredmény](records/memory-evaluations/{item['id']}.json)")]
        if item["metrics"]:
            k = item["k"]
            lines += ["", f"| Rangsor | Recall@{k} | MRR@{k} |", "| --- | --- | --- |"]
            for method, label in (("word_overlap", "Szóegyezés"), ("tfidf", "TF-IDF")):
                metrics = item["metrics"][method]
                lines.append(f"| {label} | {metrics['recall_at_k']:.3f} | {metrics['mrr_at_k']:.3f} |")
    diagnostic_runs = ledger.records("forecast-diagnostics")
    if diagnostic_runs:
        item = max(diagnostic_runs, key=lambda row: (row["checked_at"], row["id"]))
        lines += ["", "## Valószínűségi diagnosztika", "",
                  f"[Kalibrációs tartományok és mintaszámok](records/forecast-diagnostics/{item['id']}.json)", "",
                  "| Időtáv | Pontozható / esedékes | Brier | Log loss |",
                  "| --- | --- | --- | --- |"]
        for group in item["horizons"]:
            brier_value = f"{group['brier']:.4f}" if group["scored"] else "–"
            loss = f"{group['log_loss']:.4f}" if group["scored"] else "–"
            lines.append(f"| {group['horizon_days']} nap | {group['scored']} / {group['due']} | {brier_value} | {loss} |")
    mind_runs = ledger.records("mind-evaluations")
    if mind_runs:
        latest = max(mind_runs, key=lambda item: item["checked_at"])
        lines += [
            "", "## MIND-small hírrangsorolás", "",
            (f"{latest['evaluated_impressions']} értékelt megjelenés "
             f"[Eredmény](records/mind-evaluations/{latest['id']}.json)"),
            "", "| Rangsor | MRR | nDCG@10 |", "| --- | --- | --- |",
        ]
        for key, label in (("popularity", "Népszerűség"), ("category_history", "Korábbi kategóriaérdeklődés")):
            metrics = latest["metrics"][key]
            lines.append(f"| {label} | {metrics['mrr']:.4f} | {metrics['ndcg_at_10']:.4f} |")
    return "\n".join(lines) + "\n"


def write_report(ledger):
    atomic_text(ledger.output / "README.md", report(ledger))
