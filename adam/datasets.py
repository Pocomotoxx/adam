import csv
import hashlib
import io
import json
import math
import re
from contextlib import contextmanager
from http.client import HTTPException
from tempfile import TemporaryFile
from time import monotonic
from urllib.error import URLError
from urllib.parse import quote
from urllib.request import Request, build_opener
from zipfile import BadZipFile, ZipFile

from .core import TOPICS, daily_slot, identifier, instant, timestamp
from .feeds import AllowlistedRedirects, fetch_url

API = "https://www.kaggle.com/api/v1/datasets"
HOSTS = ["www.kaggle.com", "storage.googleapis.com"]
HANDLE = re.compile(r"[a-z0-9-]+/[a-z0-9-]+")
SHA256 = re.compile(r"[0-9a-f]{64}")
CHUNK = 1024 * 1024


class DatasetError(ValueError):
    pass


def validate_registry(registry):
    seen = set()
    for spec in registry:
        handle, version = spec["handle"], spec["version"]
        if (not HANDLE.fullmatch(handle) or type(version) is not int or version < 1
                or (handle, version) in seen or not SHA256.fullmatch(spec["sha256"])
                or not 0 < spec["download_limit"] <= spec["csv_limit"] <= 250 * CHUNK
                or not 1900 <= spec["first_year"] <= spec["last_year"] <= 2100
                or spec["layout"] not in {"world-bank-wide", "country-year"}):
            raise DatasetError("invalid_dataset_registry")
        instant(spec["published_at"])
        seen.add((handle, version))
        pairs = {(item["country"], item["metric"]) for item in spec["series"]}
        if not pairs or len(spec["series"]) != len(pairs):
            raise DatasetError("duplicate_or_empty_series")
        for item in spec["series"]:
            reference = item["reference"]
            if (item["topic"] not in TOPICS or not spec["first_year"] <= reference["year"] <= spec["last_year"]
                    or not math.isfinite(reference["value"]) or not 0 <= reference["tolerance"] < math.inf
                    or not item["minimum"] <= reference["value"] <= item["maximum"]):
                raise DatasetError("invalid_dataset_reference")


def kaggle_metadata(spec):
    return json.loads(fetch_url(f"{API}/view/{spec['handle']}", ["www.kaggle.com"]))


def verify_metadata(spec, metadata):
    owner = spec["handle"].split("/")[0]
    if (metadata.get("ref") != spec["handle"] or metadata.get("ownerRef") != owner
            or metadata.get("isPrivate") is not False or metadata.get("licenseName") != spec["license"]):
        raise DatasetError("kaggle_metadata_changed")
    if not any(
        version.get("versionNumber") == spec["version"] and version.get("status") == "Ready"
        and instant(version["creationDate"]) == instant(spec["published_at"])
        for version in metadata.get("versions", [])
    ):
        raise DatasetError("kaggle_version_unavailable")


@contextmanager
def kaggle_file(spec):
    name = quote(spec["file"], safe="")
    url = f"{API}/download/{spec['handle']}/{name}?datasetVersionNumber={spec['version']}"
    request = Request(url, headers={"User-Agent": "ADAM-Kaggle/1.0", "Accept-Encoding": "identity"})
    expires = monotonic() + 120
    opener = build_opener(AllowlistedRedirects(HOSTS))
    with TemporaryFile() as file, opener.open(request, timeout=18) as response:
        if response.status != 200 or response.headers.get_content_type() not in {
            "application/zip", "application/octet-stream", "text/csv",
        }:
            raise DatasetError("unexpected_kaggle_response")
        while chunk := response.read(CHUNK):
            if file.tell() + len(chunk) > spec["download_limit"] or monotonic() > expires:
                raise DatasetError("kaggle_download_limit")
            file.write(chunk)
        file.seek(0)
        yield file


@contextmanager
def csv_stream(file, spec):
    member = spec.get("zip_member")
    if member:
        with ZipFile(file) as archive:
            if archive.namelist() != [member] or archive.getinfo(member).file_size > spec["csv_limit"]:
                raise DatasetError("unexpected_kaggle_archive")
            with archive.open(member) as verified:
                yield verified
    else:
        yield file


def dataset_statistics(file, spec):
    with csv_stream(file, spec) as raw:
        if hashlib.file_digest(raw, "sha256").hexdigest() != spec["sha256"]:
            raise DatasetError("kaggle_checksum_mismatch")
        raw.seek(0)
        with io.TextIOWrapper(raw, encoding="utf-8-sig", newline="") as stream:
            return checked_series(csv.DictReader(stream, strict=True), spec)


def checked_series(reader, spec):
    years = range(spec["first_year"], spec["last_year"] + 1)
    series = {(item["country"], item["metric"]): item for item in spec["series"]}
    countries = {key[0] for key in series}
    points = {key: {} for key in series}
    wide = spec["layout"] == "world-bank-wide"
    fields = {"Country Code", "Indicator Code", *map(str, years)} if wide else {
        "ISO3", "Year", *(item["metric"] for item in series.values()),
    }
    header = reader.fieldnames or []
    if not fields.issubset(header) or len(header) != len(set(header)):
        raise DatasetError("kaggle_csv_schema")
    wide_seen = set()
    for row in reader:
        if wide:
            key = (row["Country Code"], row["Indicator Code"])
            if key in series:
                if key in wide_seen:
                    raise DatasetError("duplicate_kaggle_series")
                wide_seen.add(key)
                for year in years:
                    add_point(points[key], series[key], year, row[str(year)])
        elif row["ISO3"] in countries:
            year = int(row["Year"])
            if year in years:
                for key, item in series.items():
                    if key[0] == row["ISO3"]:
                        add_point(points[key], item, year, row[key[1]])
    return [summarize(item, points[key], len(years)) for key, item in series.items()]


def add_point(points, series, year, raw):
    if year in points:
        raise DatasetError("duplicate_kaggle_period")
    if raw is None:
        raise DatasetError("incomplete_kaggle_csv_row")
    value = float(raw) if raw.strip() else None
    if value is not None and not series["minimum"] <= value <= series["maximum"]:
        raise DatasetError("invalid_kaggle_value")
    points[year] = value


def summarize(series, points, expected):
    present = sorted((year, value) for year, value in points.items() if value is not None)
    reference = series["reference"]
    checked = points.get(reference["year"])
    if len(present) < series["minimum_years"]:
        raise DatasetError("insufficient_kaggle_series_coverage")
    if checked is None or abs(checked - reference["value"]) > reference["tolerance"]:
        raise DatasetError("kaggle_reference_mismatch")
    first, last = present[0], present[-1]
    return {
        "topic": series["topic"], "country": series["country"], "metric": series["label"],
        "provider": series["provider"], "unit": series["unit"],
        "first_year": first[0], "first_value": round(first[1], 4),
        "last_year": last[0], "last_value": round(last[1], 4), "observed_years": len(present),
        "expected_years": expected, "reference_year": reference["year"],
        "reference_url": reference["url"],
        "reference_delta": round(abs(checked - reference["value"]), 6),
        "reference_tolerance": reference["tolerance"],
    }


def collect_datasets(ledger, registry, now, metadata_loader=kaggle_metadata, file_loader=kaggle_file):
    slot = daily_slot(now)
    for spec in registry:
        if instant(spec["published_at"]) > now:
            continue
        key = identifier(spec)
        attempt = identifier([key, slot])
        if ledger.get("datasets", key) or ledger.get("dataset-errors", attempt):
            continue
        try:
            verify_metadata(spec, metadata_loader(spec))
            with file_loader(spec) as file:
                statistics = dataset_statistics(file, spec)
        except (URLError, OSError, HTTPException, ValueError, TypeError, KeyError, csv.Error, BadZipFile) as error:
            reason = str(error) if isinstance(error, DatasetError) else type(error).__name__
            ledger.put("dataset-errors", attempt, {
                "handle": spec["handle"], "version": spec["version"],
                "checked_at": timestamp(now), "reason": reason,
            })
            continue
        ledger.put("datasets", key, {
            "handle": spec["handle"], "version": spec["version"], "file": spec["file"],
            "url": f"https://www.kaggle.com/datasets/{spec['handle']}/versions/{spec['version']}",
            "publisher": spec["publisher"], "license": spec["license"], "license_url": spec["license_url"],
            "published_at": spec["published_at"], "validated_at": timestamp(now),
            "sha256": spec["sha256"], "note": spec["note"], "statistics": statistics,
        })


def context_for_topic(ledger, registry, topic, now):
    for spec in registry:
        row = ledger.get("datasets", identifier(spec))
        if not row or instant(row["validated_at"]) > now or instant(row["published_at"]) > now:
            continue
        statistics = [{key: value for key, value in item.items() if key != "reference_url"}
                      for item in row["statistics"] if item["topic"] == topic]
        if statistics:
            yield {"id": row["id"], "publisher": row["publisher"], "version": row["version"],
                   "note": row["note"], "statistics": statistics}
