import csv
import hashlib
import io
import math
import re
from collections import Counter
from time import strptime
from zipfile import BadZipFile, ZipFile

from .core import identifier, timestamp

NEWS_ID = re.compile(r"N[0-9]+")
VERSION = 1
MEMBER_LIMIT = 250 * 1024 * 1024
ARCHIVE_LIMIT = 100 * 1024 * 1024
SOURCE = "https://msnews.github.io/"
LICENSE = "https://github.com/msnews/MIND/blob/master/MSR%20License_Data.pdf"


class MindError(ValueError):
    pass


def archive_digest(stream):
    if not 0 < stream.seek(0, io.SEEK_END) <= ARCHIVE_LIMIT:
        raise MindError("MIND-small archive exceeds the supported size")
    stream.seek(0)
    return hashlib.file_digest(stream, "sha256").hexdigest()


def tsv_rows(archive, member, columns):
    matching = [info for info in archive.infolist() if info.filename == member]
    if len(matching) != 1 or not 0 < matching[0].file_size <= MEMBER_LIMIT:
        raise MindError(f"Expected one bounded {member} member")
    with archive.open(matching[0]) as raw, io.TextIOWrapper(raw, encoding="utf-8-sig", newline="") as stream:
        for row in csv.reader(stream, delimiter="\t", quoting=csv.QUOTE_NONE):
            if len(row) != columns:
                raise MindError(f"Unexpected column count in {member}")
            yield row


def read_news(archive):
    categories = {}
    for key, category, *_ in tsv_rows(archive, "news.tsv", 8):
        if not NEWS_ID.fullmatch(key) or not category or key in categories:
            raise MindError("Invalid news ID, category, or duplicate in news.tsv")
        categories[key] = category
    return categories


def impressions(archive):
    for _, _, time, history, candidates in tsv_rows(archive, "behaviors.tsv", 5):
        try:
            when = strptime(time, "%m/%d/%Y %I:%M:%S %p")
        except ValueError:
            raise MindError("Invalid MIND impression timestamp") from None
        displayed = {}
        for candidate in candidates.split():
            article, _, click = candidate.rpartition("-")
            if not NEWS_ID.fullmatch(article) or click not in {"0", "1"} or article in displayed:
                raise MindError("Invalid, duplicate, or unlabeled impression candidate")
            displayed[article] = int(click)
        if not displayed:
            raise MindError("Empty candidate list")
        yield when, history.split(), displayed


def score_ranking(ranked):
    hits = sum(ranked)
    mrr = sum(click / rank for rank, click in enumerate(ranked, 1)) / hits
    dcg = sum(click / math.log2(rank + 1) for rank, click in enumerate(ranked[:10], 1))
    ideal = sum(1 / math.log2(rank + 1) for rank in range(1, min(10, hits) + 1))
    return mrr, dcg / ideal


def measure(train, dev):
    train_categories = read_news(train)
    categories = {**train_categories, **read_news(dev)}
    clicks = Counter()
    train_count = 0
    train_end = None
    for when, _, displayed in impressions(train):
        if displayed.keys() - train_categories.keys():
            raise MindError("Unknown training candidate in MIND-small")
        clicks.update(article for article, clicked in displayed.items() if clicked)
        train_count += 1
        train_end = max(train_end, when) if train_end else when
    totals = {"popularity": [0.0, 0.0], "category_history": [0.0, 0.0]}
    evaluated = skipped = 0
    for when, history, displayed in impressions(dev):
        if (train_end and when < train_end) or displayed.keys() - categories.keys():
            raise MindError("Validation precedes training or references an unknown candidate")
        if not any(displayed.values()):
            skipped += 1
            continue
        preferences = Counter(categories[article] for article in history if article in categories)
        orders = {
            "popularity": sorted(displayed, key=lambda key: (-clicks[key], key)),
            "category_history": sorted(
                displayed, key=lambda key: (-preferences[categories[key]], -clicks[key], key)
            ),
        }
        for strategy, order in orders.items():
            mrr, ndcg = score_ranking([displayed[item] for item in order])
            totals[strategy][0] += mrr
            totals[strategy][1] += ndcg
        evaluated += 1
    if not train_count or not evaluated:
        raise MindError("Training and labeled validation impressions are required")
    return {"training_impressions": train_count, "evaluated_impressions": evaluated,
            "skipped_impressions": skipped, "metrics": {
                strategy: {"mrr": round(mrr / evaluated, 8), "ndcg_at_10": round(ndcg / evaluated, 8)}
                for strategy, (mrr, ndcg) in totals.items()
            }}


def run_mind(ledger, train_path, dev_path, now):
    try:
        with train_path.open("rb") as train_file, dev_path.open("rb") as dev_file:
            train_sha, dev_sha = archive_digest(train_file), archive_digest(dev_file)
            if train_sha == dev_sha:
                raise MindError("MIND training and validation archives must differ")
            key = identifier([VERSION, train_sha, dev_sha])
            existing = ledger.get("mind-evaluations", key)
            if existing:
                return existing
            with ZipFile(train_file) as train, ZipFile(dev_file) as dev:
                stats = measure(train, dev)
    except (OSError, BadZipFile, csv.Error, UnicodeError):
        raise MindError("Cannot read the supplied MIND-small archives") from None
    record = {
        **stats, "dataset": "MIND-small", "method_version": VERSION,
        "train_sha256": train_sha, "dev_sha256": dev_sha,
        "source_url": SOURCE, "license_url": LICENSE, "checked_at": timestamp(now),
    }
    ledger.put("mind-evaluations", key, record)
    return {**record, "id": key}
