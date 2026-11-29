import hashlib
import io
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from zipfile import ZipFile

from adam.core import Ledger, identifier, instant
from adam.datasets import (
    DatasetError,
    collect_datasets,
    context_for_topic,
    dataset_statistics,
    validate_registry,
)
from adam.pipeline import Pipeline
from adam.report import report

NOW = instant("2030-01-02T06:23:00Z")
CSV = b"ISO3,Year,Share\nHUN,2020,40\nHUN,2021,41\n"


def registry_entry(body=CSV):
    return {
        "handle": "example/test-dataset", "version": 1, "published_at": "2029-01-01T00:00:00Z",
        "sha256": hashlib.sha256(body).hexdigest(), "file": "data.csv",
        "download_limit": 4096, "csv_limit": 4096, "layout": "country-year",
        "publisher": "Example", "license": "CC0", "license_url": "https://example.com/license",
        "note": "Történeti adat.", "first_year": 2020, "last_year": 2021,
        "series": [{"country": "HUN", "metric": "Share", "label": "Arány", "topic": "society",
                    "unit": "%", "provider": "Example", "minimum": 0, "maximum": 100,
                    "minimum_years": 2, "reference": {"year": 2020, "value": 40, "tolerance": 0,
                                                        "url": "https://example.com/reference"}}],
    }


def metadata(spec):
    return {"ref": spec["handle"], "ownerRef": "example", "isPrivate": False, "licenseName": "CC0",
            "versions": [{"versionNumber": 1, "status": "Ready", "creationDate": spec["published_at"]}]}


@contextmanager
def file_loader(_):
    yield io.BytesIO(CSV)


class DatasetTests(unittest.TestCase):
    def test_publish_verified_statistics_once_and_gate_as_of(self):
        with tempfile.TemporaryDirectory() as directory:
            ledger = Ledger(Path(directory))
            spec = registry_entry()
            validate_registry([spec])
            collect_datasets(ledger, [spec], NOW, metadata, file_loader)
            collect_datasets(ledger, [spec], NOW, metadata, file_loader)
            (record,) = ledger.records("datasets")
            self.assertEqual(record["statistics"][0]["last_value"], 41)
            self.assertEqual(record["statistics"][0]["observed_years"], 2)
            self.assertEqual(record["id"], identifier(spec))
            self.assertEqual(next(context_for_topic(ledger, [spec], "society", NOW))["id"], record["id"])
            self.assertEqual(list(context_for_topic(ledger, [spec], "ai", NOW)), [])
            self.assertEqual(list(context_for_topic(ledger, [spec], "society", instant(spec["published_at"]))), [])
            self.assertIn("Ellenőrzött Kaggle-adatkészletek", report(ledger))

    def test_registry_rejects_wrong_versions_and_records_attempt_only_once(self):
        with tempfile.TemporaryDirectory() as directory:
            ledger = Ledger(Path(directory))
            spec = registry_entry()
            wrong = {**metadata(spec), "licenseName": "Changed"}
            collect_datasets(ledger, [spec], NOW, lambda _: wrong, file_loader)
            collect_datasets(ledger, [spec], NOW, metadata, file_loader)
            (failure,) = ledger.records("dataset-errors")
            self.assertEqual(failure["reason"], "kaggle_metadata_changed")
            self.assertEqual(ledger.records("datasets"), [])

    def test_rejects_schema_content_and_reference_drift(self):
        with self.assertRaisesRegex(DatasetError, "checksum"):
            dataset_statistics(io.BytesIO(CSV + b"\n"), registry_entry())
        for body, failure in (
            (CSV.replace(b"Share", b"Wrong"), "schema"),
            (CSV.replace(b",40", b",35"), "reference_mismatch"),
            (CSV.replace(b",40", b",NaN"), "invalid_kaggle_value"),
            (CSV + b"HUN,2020,40\n", "duplicate_kaggle_period"),
        ):
            with self.subTest(failure=failure), self.assertRaisesRegex(DatasetError, failure):
                dataset_statistics(io.BytesIO(body), registry_entry(body))

    def test_reads_only_expected_file_from_archive(self):
        with io.BytesIO() as buffer:
            with ZipFile(buffer, "w") as archive:
                archive.writestr("table.csv", CSV)
            self.assertEqual(dataset_statistics(buffer, {**registry_entry(), "zip_member": "table.csv"})[0]
                             ["reference_delta"], 0)
            with self.assertRaisesRegex(DatasetError, "unexpected_kaggle_archive"):
                dataset_statistics(buffer, {**registry_entry(), "zip_member": "other.csv"})

    def test_historical_data_can_support_analysis_without_issuing_forecast(self):
        class Analyst:
            name = "test-model"
            provider = "custom"

            def __init__(self):
                self.roles = []

            def call(self, role, data):
                self.roles.append(role)
                return {"conclusion": "A történeti mutató emelkedett.", "uncertainty": "Régi adat.",
                        "evidence_ids": [data["historical_kaggle_statistics"][0]["id"]]}

        with tempfile.TemporaryDirectory() as directory:
            ledger = Ledger(Path(directory))
            spec = registry_entry()
            collect_datasets(ledger, [spec], NOW, metadata, file_loader)
            model = Analyst()
            pipeline = Pipeline(ledger, {"sources": [], "datasets": [spec]}, {"version": "test"}, model, [])
            pipeline.analyze_topic("2030-01-02", "society", NOW, {}, {})
            self.assertEqual(model.roles, ["analyst"])
            self.assertEqual(ledger.records("forecasts"), [])
            self.assertEqual(ledger.records("analyses")[0]["forecast_status"], "historical_only")
            self.assertEqual(ledger.records("analyses")[0]["claim_check"]["unsupported"], [])


if __name__ == "__main__":
    unittest.main()
