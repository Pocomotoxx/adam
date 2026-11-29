import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile

from adam.core import Ledger, instant
from adam.mind import MindError, run_mind
from adam.pipeline import Pipeline
from adam.report import report

NOW = instant("2030-01-02T06:23:00Z")
NEWS = (
    "N1\ttechnology\tapps\tRestricted title\tRestricted abstract\turl\t[]\t[]\n"
    "N2\teconomy\tpolicy\tOther title\tOther abstract\turl\t[]\t[]\n"
)


def archive(path, behaviors):
    with ZipFile(path, "w") as data:
        data.writestr("news.tsv", NEWS)
        data.writestr("behaviors.tsv", behaviors)


class MindTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        self.ledger = Ledger(root / "ledger")
        self.train, self.dev = root / "train.zip", root / "dev.zip"
        archive(self.train, "1\tU11\t11/11/2019 8:00:00 AM\t\tN1-1 N2-0\n")
        archive(self.dev, "2\tU21\t11/12/2019 8:00:00 AM\tN2\tN1-0 N2-1\n")

    def test_automatic_collection_records_only_aggregate_and_does_not_repeat_an_archive_pair(self):
        pipeline = Pipeline(self.ledger, {"sources": [], "mind_archives": (self.train, self.dev)}, {}, None, [])
        pipeline.collect(NOW)
        pipeline.collect(NOW)
        (result,) = self.ledger.records("mind-evaluations")
        self.assertEqual(result["evaluated_impressions"], 1)
        self.assertEqual(result["metrics"]["popularity"]["mrr"], 0.5)
        self.assertEqual(result["metrics"]["category_history"]["ndcg_at_10"], 1.0)
        self.assertNotIn("U21", str(result))
        self.assertNotIn("Restricted", str(result))
        self.assertIn("MIND-small hírrangsorolás", report(self.ledger))

    def test_rejects_reversed_splits_and_unlabeled_data(self):
        with self.assertRaisesRegex(MindError, "precedes training"):
            run_mind(self.ledger, self.dev, self.train, NOW)
        archive(self.dev, "2\tU21\t11/12/2019 8:00:00 AM\tN2\tN1 N2\n")
        with self.assertRaisesRegex(MindError, "unlabeled"):
            run_mind(self.ledger, self.train, self.dev, NOW)
        self.assertEqual(self.ledger.records("mind-evaluations"), [])


if __name__ == "__main__":
    unittest.main()
