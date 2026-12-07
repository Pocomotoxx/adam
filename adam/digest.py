"""Deterministic "what changed" facts for the analyst.

The analyst receives these precomputed numbers next to the raw statistics, so it can quote
them instead of calculating (and sometimes miscalculating) itself. Everything here is plain
arithmetic on the stored Kaggle series endpoints and the Epoch AI snapshots; no model is
called and the standard library is enough.

The ledger keeps only the first and last point of every Kaggle series, so changes are
computed between those two endpoints. Years in between are not known.
"""
from collections import defaultdict
from datetime import date
from statistics import median

NOTE = ("Előre kiszámolt tények modellhívás nélkül. A Kaggle-idősoroknál csak az első és az utolsó "
        "év értéke ismert, a köztes évek nem. Az Epoch AI legutolsó naptári éve részleges, és a legutóbbi "
        "évek darabszáma az adatbázis késése miatt alulbecsült lehet. A change_pct_from_X_to_Y mező kizárólag "
        "az X és Y teljes év közti változás; a részleges évre nincs kiszámolt változás.")


def percent(part, whole):
    return round(100 * part / whole, 2) if whole else None


def series_change(item):
    years = item["last_year"] - item["first_year"]
    first, last = item["first_value"], item["last_value"]
    change = last - first
    return {
        "country": item["country"], "metric": item["metric"], "unit": item["unit"],
        "first_year": item["first_year"], "first_value": first,
        "last_year": item["last_year"], "last_value": last,
        "change": round(change, 4),
        "change_per_year": round(change / years, 4) if years > 0 else None,
        "relative_change_pct": percent(change, abs(first)),
        "cagr_pct": round(100 * ((last / first) ** (1 / years) - 1), 2)
        if years > 0 and first > 0 and last > 0 else None,
    }


def country_gaps(rows):
    groups = defaultdict(list)
    for row in rows:
        groups[(row["metric"], row["unit"], row["first_year"], row["last_year"])].append(row)
    gaps = []
    for (metric, unit, first_year, last_year), members in sorted(groups.items()):
        members = sorted(members, key=lambda row: row["country"])
        for index, left in enumerate(members):
            for right in members[index + 1:]:
                before = round(left["first_value"] - right["first_value"], 4)
                after = round(left["last_value"] - right["last_value"], 4)
                gaps.append({
                    "metric": metric, "unit": unit, "first_year": first_year, "last_year": last_year,
                    "countries": [left["country"], right["country"]],
                    "gap_first": before, "gap_last": after, "gap_change": round(after - before, 4),
                    "gap_is": "az első ország értéke mínusz a másodiké",
                    "gap_trend": "szűkült" if abs(after) < abs(before)
                    else "nőtt" if abs(after) > abs(before) else "változatlan",
                })
    return gaps


def cohort_changes(label, stats, snapshot):
    counts = {int(year): count for year, count in stats["release_counts_by_year"].items()}
    last = snapshot.year - 1
    window = [counts.get(year, 0) for year in range(last - 3, last + 1)]
    latest = stats["last_publication_date"]
    # The years are part of the key names: with relative names ("year before") a model attached
    # the change between two complete years to the running, partial year.
    result = {
        "cohort": label, "models": stats["models"], "last_complete_year": last,
        f"releases_in_{last - 1}": counts.get(last - 1, 0),
        f"releases_in_{last}": counts.get(last, 0),
        f"change_pct_from_{last - 1}_to_{last}":
            percent(counts.get(last, 0) - counts.get(last - 1, 0), counts.get(last - 1, 0)),
        f"median_releases_{last - 3}_to_{last}": median(window),
        f"releases_in_{snapshot.year}_partial_year": counts.get(snapshot.year, 0),
        "days_since_last_release": (snapshot - date.fromisoformat(latest)).days if latest else None,
    }
    return result


def previous_snapshot(ledger, snapshot_date):
    earlier = [record for record in ledger.records("ai-baselines") if record["snapshot_date"] < snapshot_date]
    return max(earlier, key=lambda record: record["snapshot_date"], default=None)


def snapshot_diff(current, previous):
    cohorts = {}
    for label, now in current["cohorts"].items():
        before = previous["cohorts"].get(label)
        if not before:
            continue
        entry = {"models_added": now["models"] - before["models"],
                 "last_release_before": before["last_publication_date"],
                 "last_release_now": now["last_publication_date"]}
        for metric in ("training_compute_flop", "parameters"):
            old = before["estimates"][metric]["confident_median"]
            new = now["estimates"][metric]["confident_median"]
            if old and new:
                entry[f"{metric}_confident_median_change_pct"] = percent(new - old, old)
        cohorts[label] = entry
    return {"previous_snapshot_date": previous["snapshot_date"], "cohorts": cohorts}


def build(kaggle, epoch=None, previous=None):
    """Return the facts to add to the analyst context, or an empty dict when there is nothing."""
    digest = {}
    rows = [series_change(item) for entry in kaggle for item in entry["statistics"]]
    if rows:
        digest["kaggle_series_changes"] = rows
        gaps = country_gaps(rows)
        if gaps:
            digest["kaggle_country_gaps"] = gaps
    if epoch:
        snapshot = date.fromisoformat(epoch["snapshot_date"])
        facts = {"snapshot_date": epoch["snapshot_date"],
                 "cohorts": [cohort_changes(label, stats, snapshot) for label, stats in epoch["cohorts"].items()]}
        if previous:
            facts["changes_since_previous_snapshot"] = snapshot_diff(epoch, previous)
        digest["epoch_ai"] = facts
    if digest:
        digest["note"] = NOTE
    return digest
