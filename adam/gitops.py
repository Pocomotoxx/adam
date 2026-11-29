import argparse
import base64
import os
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import urlsplit

from .core import HORIZONS, Ledger, instant, read_json, timestamp
from .evaluation import baseline
from .report import write_report

REF = "refs/heads/ledger"
INTAKE = {"collections", "observations", "matches", "datasets", "dataset-errors", "ai-baselines",
          "mind-evaluations"}
ANALYSIS = {"analyses", "forecasts", "evaluations", "matches", "reviews", "self-checks"}
STAGES = {"collect": INTAKE, "analyze": ANALYSIS, "lm-eval": {"lm-evaluations"},
          "forecast-experiment": {"forecast-experiments"},
          "statistics": {"memory-evaluations", "forecast-diagnostics"}}


def git(*args, cwd=None, env=None, check=True):
    return subprocess.run(
        ["git", *args], cwd=cwd, env=env, text=True, capture_output=True,
        check=check, timeout=120,
    )


def snapshot(state):
    result = git("ls-remote", "--exit-code", "--heads", "origin", REF, check=False)
    if result.returncode == 2:
        git("init", "--initial-branch=ledger", str(state))
    elif result.returncode == 0:
        git("fetch", "--no-tags", "origin", REF)
        git("worktree", "add", "--detach", str(state), "FETCH_HEAD")
    else:
        raise RuntimeError("Could not verify the remote ledger branch")


def apply_delta(ledger, patch, stage, now):
    allowed = STAGES[stage]
    files = sorted(path for path in patch.rglob("*") if path.is_file() or path.is_symlink())
    for path in files:
        parts = path.relative_to(patch).parts
        if (len(parts) != 3 or parts[0] != "records" or parts[1] not in allowed
                or path.suffix != ".json" or path.is_symlink() or path.stat().st_size > 300_000):
            raise ValueError("Unexpected file in publication delta")
        kind, key = parts[1], path.stem
        record = read_json(path)
        if record.get("id") != key or record.get("schema_version") != 1:
            raise ValueError("Unexpected publication record metadata")
        if kind == "forecasts":
            generated = record["issued_at"]
            existing = ledger.get(kind, key)
            issued = instant(existing["issued_at"]) if existing else now
            record = {
                **record, "proposal_at": generated, "issued_at": timestamp(issued),
                "deadlines": {str(day): timestamp(issued + timedelta(days=day)) for day in HORIZONS},
                "baseline": existing["baseline"] if existing else {
                    str(day): baseline(record["topic"], day, ledger, issued) for day in HORIZONS},
            }
        ledger.put(kind, key, record)


def publish(state, patch, stage, token=None):
    remote = git("remote", "get-url", "origin").stdout.strip()
    snapshot(state)
    ledger = Ledger(state)
    apply_delta(ledger, patch, stage, datetime.now(UTC))
    if not git("status", "--porcelain", cwd=state).stdout:
        return
    write_report(ledger)
    git("add", "--", "records", "README.md", cwd=state)
    git("-c", "user.name=github-actions[bot]",
        "-c", "user.email=41898282+github-actions[bot]@users.noreply.github.com",
        "commit", "-m", f"ADAM {stage} {os.environ.get('GITHUB_RUN_ID', 'local')}", cwd=state)
    env = os.environ.copy()
    if token:
        parts = urlsplit(remote)
        if (parts.scheme, parts.netloc) != ("https", "github.com"):
            raise ValueError("GitHub token can only be sent to github.com")
        credential = base64.b64encode(f"x-access-token:{token}".encode()).decode()
        env.update({"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "http.https://github.com/.extraheader",
                    "GIT_CONFIG_VALUE_0": f"AUTHORIZATION: basic {credential}"})
        env.pop("LEDGER_TOKEN", None)
    result = git("push", remote, f"HEAD:{REF}", cwd=state, env=env, check=False)
    if result.returncode:
        raise RuntimeError("Ledger push failed. The next workflow run can retry from the remote state.")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=("snapshot", "publish"))
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--patch", type=Path)
    parser.add_argument("--stage", choices=STAGES)
    args = parser.parse_args()
    if args.command == "snapshot":
        snapshot(args.state.resolve())
    elif args.patch and args.stage:
        publish(args.state.resolve(), args.patch.resolve(), args.stage, os.environ.get("LEDGER_TOKEN"))
    else:
        parser.error("publish requires --patch and --stage")


if __name__ == "__main__":
    main()
