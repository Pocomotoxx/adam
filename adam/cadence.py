"""Cadence model for recurring feed items.

Many official feeds repeat: the same kind of release comes out every few weeks. This
module groups feed items into series by their normalized title, measures the gaps between
releases with robust statistics, and turns them into

  * a probability that the next release lands within 3, 5, 10 or 20 days, given how long
    ago the last one came out (an empirical, smoothed hazard),
  * a silence alert per source: quieter than 1.5 times the longest gap seen in its history,
  * a walk-forward backtest of the probabilities on the feed's own history.

It needs titles, which the public ledger deliberately does not store, so it works on the
live feeds and writes a JSON file for the weekly report only. Nothing is written to the
ledger and the pipeline does not import this module. Only the standard library is used.

    python -m adam.cadence --output cadence.json
"""
import argparse
import json
import re
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path
from statistics import median

from .core import HORIZONS, ROOT, instant, read_json
from .evaluation import normalize
from .feeds import read_sources

MIN_DATES = 4
MIN_LONGER = 3
SILENCE_FACTOR = 1.5
MIN_SILENCE_DAYS = 2
MIN_GAPS_FOR_SILENCE = 5
MIN_KNOWN_GAPS = 2
MONTHS = {"january", "february", "march", "april", "may", "june", "july", "august", "september",
          "october", "november", "december", "jan", "feb", "mar", "apr", "jun", "jul", "aug", "sep",
          "sept", "oct", "nov", "dec"}
LABEL_WORDS = 8


def template(title):
    """Normalized title without numbers and month names, so a recurring item has one key."""
    words = [word for word in normalize(title).split()
             if word not in MONTHS and not any(character.isdigit() for character in word)]
    return " ".join(words)


def gaps_between(moments):
    ordered = sorted(set(moments))
    return [(later - earlier).total_seconds() / 86400 for earlier, later in zip(ordered, ordered[1:])]


def window_probability(gaps, age, horizon):
    """P(next release within `horizon` days | `age` days since the last one), smoothed."""
    longer = [gap for gap in gaps if gap > age]
    if len(longer) < MIN_LONGER:
        return None
    return round((sum(gap <= age + horizon for gap in longer) + 0.5) / (len(longer) + 1), 4)


def mad(values):
    centre = median(values)
    return median(abs(value - centre) for value in values)


def dated(entries):
    return [(entry, instant(entry["published_from"])) for entry in entries if entry.get("published_from")]


def build_series(entries):
    groups = defaultdict(list)
    for entry, moment in dated(entries):
        key = template(entry["title"])
        if key:
            groups[(entry["source_id"], key)].append(moment)
    series = []
    for (source, key), moments in sorted(groups.items()):
        distinct = sorted(set(moments))
        if len(distinct) >= MIN_DATES:
            series.append({"source": source, "template": key, "moments": distinct,
                           "gaps": gaps_between(distinct)})
    return series


def describe(series, now):
    gaps = series["gaps"]
    last = series["moments"][-1]
    age = (now - last).total_seconds() / 86400
    return {
        "source": series["source"], "label": " ".join(series["template"].split()[:LABEL_WORDS]),
        "occurrences": len(series["moments"]), "median_gap_days": round(median(gaps), 1),
        "mad_days": round(mad(gaps), 1), "last": last.date().isoformat(), "days_since_last": round(age, 1),
        "overdue": age > median(gaps) + 3 * max(mad(gaps), 1),
        "probability": {str(day): window_probability(gaps, age, day) for day in HORIZONS},
    }


def source_health(entries, now):
    rows = {}
    for entry in entries:
        row = rows.setdefault(entry["source_id"], {"source": entry["source_id"], "items": 0, "moments": []})
        row["items"] += 1
        if entry.get("published_from"):
            row["moments"].append(instant(entry["published_from"]))
    result = []
    for source, row in sorted(rows.items()):
        gaps = gaps_between(row["moments"])
        info = {"source": source, "items": row["items"], "dated": len(set(row["moments"]))}
        if len(gaps) >= MIN_GAPS_FOR_SILENCE:
            # Silent means quieter than ever before in the observed history (with some margin).
            last = max(row["moments"])
            age = (now - last).total_seconds() / 86400
            info |= {"median_gap_days": round(median(gaps), 2), "longest_gap_days": round(max(gaps), 2),
                     "days_since_last": round(age, 1),
                     "silent": age > max(SILENCE_FACTOR * max(gaps), MIN_SILENCE_DAYS)}
        result.append(info)
    return result


def marker_table(series, sources, now):
    """The probability that each configured marker shows up again, from matching series."""
    rows = []
    for source in sources:
        for marker in source["markers"]:
            needle = f" {normalize(marker)} "
            for item in series:
                if item["source"] == source["id"] and needle in f" {item['template']} ":
                    rows.append({"marker": marker, **describe(item, now)})
    return rows


def backtest(all_series):
    """Walk forward through each series: predict every gap from the gaps before it."""
    rows = defaultdict(lambda: {"n": 0, "model": 0.0, "constant": 0.0})
    for series in all_series:
        gaps = series["gaps"]
        for index in range(MIN_KNOWN_GAPS, len(gaps)):
            for day in HORIZONS:
                known = gaps[:index]
                probability = (sum(gap <= day for gap in known) + 0.5) / (len(known) + 1)
                outcome = int(gaps[index] <= day)
                rows[day]["n"] += 1
                rows[day]["model"] += (probability - outcome) ** 2
                rows[day]["constant"] += (0.5 - outcome) ** 2
    return {str(day): {"n": row["n"], "model_brier": round(row["model"] / row["n"], 4),
                       "constant_brier": round(row["constant"] / row["n"], 4)}
            for day, row in sorted(rows.items()) if row["n"]}


def analyze(entries, sources, now):
    series = build_series(entries)
    return {
        "generated_at": now.isoformat(timespec="seconds"),
        "sources": source_health(entries, now),
        "series": [describe(item, now) for item in series],
        "markers": marker_table(series, sources, now),
        "backtest": backtest(series),
    }


def main():
    parser = argparse.ArgumentParser(description="Ütemmodell a hírfolyamok ismétlődő sorozataira")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--now", type=instant)
    args = parser.parse_args()
    settings = read_json(ROOT / "config" / "settings.json")
    now = args.now or datetime.now(UTC)
    entries, status = read_sources(settings["sources"], now)
    result = analyze(list(entries.values()), settings["sources"], now)
    result["source_states"] = {key: value.get("state") for key, value in status.items()}
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
