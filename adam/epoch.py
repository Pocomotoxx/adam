import csv
import hashlib
import math
from collections import Counter
from datetime import date
from pathlib import Path
from statistics import median

from .core import identifier, instant, timestamp

COHORT_FILES = {
    "all": "all_ai_models.csv",
    "notable": "notable_ai_models.csv",
    "frontier": "frontier_ai_models.csv",
    "large_scale": "large_scale_ai_models.csv",
}
FIELDS = {
    "Model", "Organization", "Publication date", "Domain", "Confidence",
    "Training compute (FLOP)", "Parameters",
}
SOURCE = "https://epoch.ai/data/ai-models"
LICENSE = "https://creativecommons.org/licenses/by/4.0/"


def positive_number(value):
    if not value.strip():
        return None
    number = float(value)
    if not math.isfinite(number) or number <= 0:
        raise ValueError("Expected a finite positive estimate")
    return number


def read_cohort(path, as_of):
    with path.open("rb") as binary:
        checksum = hashlib.file_digest(binary, "sha256").hexdigest()
    with path.open(encoding="utf-8-sig", newline="") as file:
        reader = csv.DictReader(file, strict=True)
        columns = reader.fieldnames or []
        if not FIELDS.issubset(columns) or len(columns) != len(set(columns)):
            raise ValueError(f"{path.name}: unexpected CSV columns")
        count = 0
        models = {}
        for row in reader:
            count += 1
            try:
                if None in row or any(row[key] is None for key in FIELDS):
                    raise ValueError("Malformed CSV row")
                model, organization = (" ".join(row[field].split()).casefold()
                                       for field in ("Model", "Organization"))
                published = date.fromisoformat(row["Publication date"]) if row["Publication date"] else None
                if not model or (published is not None and published > as_of):
                    raise ValueError("Missing model name or future publication date")
                key = (model, organization, published)
                record = (
                    tuple(sorted({label.strip() for label in row["Domain"].split(",") if label.strip()})),
                    row["Confidence"].strip() or "Missing",
                    positive_number(row["Training compute (FLOP)"]),
                    positive_number(row["Parameters"]),
                )
                if key in models and models[key] != record:
                    raise ValueError("Duplicate identity with conflicting source values")
                models[key] = record
            except ValueError as error:
                raise ValueError(f"{path.name} CSV line {reader.line_num}: {error}") from error
    if not models:
        raise ValueError(f"{path.name}: no models")
    return models, {"filename": path.name, "sha256": checksum, "input_rows": count,
                    "duplicate_rows": count - len(models)}


def cohort_statistics(models):
    dates = [key[2] for key in models if key[2] is not None]
    annual = Counter(day.year for day in dates)
    confidence = Counter(record[1] for record in models.values())
    domains = Counter(domain for record in models.values() for domain in record[0])
    estimates = {}
    for metric, index in (("training_compute_flop", 2), ("parameters", 3)):
        populated = [record for record in models.values() if record[index] is not None]
        confident = [record[index] for record in populated if record[1] == "Confident"]
        estimates[metric] = {"available_rows": len(populated), "confident_rows": len(confident),
                             "confident_median": median(confident) if confident else None}
    return {
        "models": len(models), "without_publication_date": len(models) - len(dates),
        "first_publication_date": min(dates).isoformat() if dates else None,
        "last_publication_date": max(dates).isoformat() if dates else None,
        "release_counts_by_year": {str(year): count for year, count in sorted(annual.items())},
        "confidence": dict(sorted(confidence.items())),
        "top_domains": dict(sorted(domains.items(), key=lambda pair: (-pair[1], pair[0]))[:8]),
        "estimates": estimates,
    }


def build_baseline(directory, snapshot_date):
    cohorts, sources = {}, {}
    for label, filename in COHORT_FILES.items():
        cohorts[label], sources[label] = read_cohort(Path(directory) / filename, snapshot_date)
    all_models = cohorts["all"]
    return {
        "format_version": 1, "snapshot_date": snapshot_date.isoformat(),
        "publisher": "Epoch AI", "title": "Data on AI models", "source_url": SOURCE,
        "license": "CC BY 4.0", "license_url": LICENSE,
        "model_identity": ["normalized model name", "normalized organization", "publication date"],
        "distinct_records_across_files": len(set().union(*cohorts.values())),
        "cohorts": {
            label: {
                **sources[label], **cohort_statistics(models),
                "records_absent_from_all": len(models.keys() - all_models.keys()),
                "differing_records_in_all": sum(
                    models[key] != all_models[key] for key in models.keys() & all_models.keys()
                ),
            }
            for label, models in cohorts.items()
        },
    }


def publish_baseline(ledger, snapshot, now):
    if not snapshot or date.fromisoformat(snapshot["snapshot_date"]) > now.date():
        return
    key = identifier(snapshot)
    if not ledger.get("ai-baselines", key):
        ledger.put("ai-baselines", key, {**snapshot, "validated_at": timestamp(now)})


def baseline_context(ledger, snapshot, now):
    if not snapshot:
        return None
    record = ledger.get("ai-baselines", identifier(snapshot))
    if not record or instant(record["validated_at"]) > now:
        return None
    cohorts = {}
    for label, stats in record["cohorts"].items():
        recent_years = sorted(stats["release_counts_by_year"])[-5:]
        cohorts[label] = {
            "models": stats["models"], "without_publication_date": stats["without_publication_date"],
            "last_publication_date": stats["last_publication_date"],
            "release_counts_by_year": {year: stats["release_counts_by_year"][year] for year in recent_years},
            "estimates": stats["estimates"],
        }
    return {
        "id": record["id"], "publisher": record["publisher"], "snapshot_date": record["snapshot_date"],
        "distinct_records_across_files": record["distinct_records_across_files"], "cohorts": cohorts,
    }
