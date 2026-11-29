import hashlib
import json
import os
import re
from datetime import UTC, datetime, time, timedelta
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import urlsplit, urlunsplit

ROOT = Path(__file__).resolve().parents[1]
HORIZONS = (3, 5, 10, 20)
TOPICS = {
    "technology": "technológia",
    "ai": "mesterséges intelligencia",
    "economy": "gazdaság",
    "society": "társadalmi rendszerek",
}
ROLES = ("Forrásfigyelő", "Témaszakértők", "Előrejelző", "Kritikus",
         "Értékelő", "Hibaanalizáló", "Önellenőrző")
SELF_CHECK_QUESTIONS = {
    "answer": "Ki vagyok én?",
    "result_explanation": "Miért ezt az eredményt kaptam meg?",
    "improvement": "Miben kell változnom, hogy holnap jobb legyek?",
}
RECORD_TYPES = {
    "collections", "observations", "analyses", "forecasts", "evaluations",
    "reviews", "self-checks", "matches", "datasets", "dataset-errors", "ai-baselines", "lm-evaluations",
    "mind-evaluations", "forecast-experiments", "memory-evaluations", "forecast-diagnostics",
}
IDENTIFIER = re.compile(r"[a-z0-9][a-z0-9-]{0,119}")


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def stable_json(value):
    return json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False) + "\n"


def atomic_text(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False, mode="w", encoding="utf-8", newline="\n") as handle:
        temporary = Path(handle.name)
        handle.write(content)
    try:
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def identifier(value):
    return hashlib.sha256(stable_json(value).encode("utf-8")).hexdigest()[:32]


def instant(value):
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        raise ValueError("Expected a timestamp with a timezone")
    return parsed.astimezone(UTC)


def timestamp(value):
    return value.astimezone(UTC).isoformat(timespec="microseconds")


def daily_slot(now):
    anchor = datetime.combine(now.date(), time(6, 23), UTC)
    return (anchor.date() if now >= anchor else (anchor - timedelta(days=1)).date()).isoformat()


def canonical_url(value, hosts):
    if not isinstance(value, str) or any(ord(character) < 33 for character in value):
        raise ValueError("Invalid URL")
    parts = urlsplit(value)
    if (parts.scheme != "https" or parts.hostname not in hosts or parts.username is not None
            or parts.password is not None or parts.port not in (None, 443)):
        raise ValueError("URL outside configured HTTPS origins")
    return urlunsplit(("https", parts.hostname, parts.path or "/", parts.query, ""))


class Ledger:
    def __init__(self, state, output=None):
        self.state = Path(state)
        self.output = Path(output) if output is not None else self.state

    def path(self, root, kind, key):
        if kind not in RECORD_TYPES or not IDENTIFIER.fullmatch(key):
            raise ValueError("Invalid record path")
        return root / "records" / kind / f"{key}.json"

    def get(self, kind, key):
        for root in (self.output, self.state):
            path = self.path(root, kind, key)
            if path.exists():
                return read_json(path)
        return None

    def records(self, kind):
        records = {}
        for root in dict.fromkeys((self.state, self.output)):
            directory = self.path(root, kind, "index").parent
            for path in sorted(directory.glob("*.json")):
                if IDENTIFIER.fullmatch(path.stem):
                    records[path.stem] = read_json(path)
        return list(records.values())

    def put(self, kind, key, data):
        record = {**data, "id": key, "schema_version": 1}
        previous = self.get(kind, key)
        if previous is not None:
            if previous != record:
                raise ValueError(f"Immutable record conflict: {kind}/{key}")
            return
        atomic_text(self.path(self.output, kind, key), stable_json(record))
