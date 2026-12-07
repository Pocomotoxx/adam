import argparse
import json
import os
import sys
from datetime import UTC, date, datetime
from pathlib import Path

from .core import ROOT, Ledger, atomic_text, identifier, instant, read_json, stable_json, timestamp
from .datasets import collect_datasets, validate_registry
from .epoch import build_baseline
from .evaluation import resolution_decisions
from .experiments import EXPERIMENTS, run_experiment
from .harness import BACKENDS, HarnessError, load_cases, run_harness
from .learning import benchmark, verified_cases
from .mind import MindError, run_mind
from .memory_eval import load_memory_cases, run_memory_evaluation
from .model import ModelClient, ModelError
from .pipeline import Pipeline
from .proposals import propose
from .proposals import render as render_proposal
from .report import write_report


def clock():
    return datetime.now(UTC)


def record_usage(ledger, model, now):
    """Keep the token counts of this run, including calls whose text was later refused."""
    calls = getattr(model, "usage_log", None)
    if not calls:
        return
    record = {"at": timestamp(now), "provider": model.provider, "model": model.name,
              "workflow_run": os.environ.get("GITHUB_RUN_ID"), "calls": calls}
    ledger.put("usage", identifier(record), record)


def main():
    parser = argparse.ArgumentParser(description="ADAM hírelemzés és előrejelzés")
    parser.add_argument("command", choices=("collect", "collect-datasets", "analyze", "evaluate", "self-check",
                                            "report", "validate", "benchmark", "build-epoch-baseline", "lm-eval",
                                            "mind-eval", "propose-examples", "forecast-experiment", "memory-eval"))
    parser.add_argument("--state", type=Path, default=Path(".adam-local"))
    parser.add_argument("--examples-output", type=Path,
                        help="propose-examples: write the extended example file here (default reviews/examples.json)")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--at", type=instant, help="Szimulált idő (ISO 8601 időzónával)")
    parser.add_argument("--candidate-prompts", type=Path)
    parser.add_argument("--candidate-settings", type=Path)
    parser.add_argument("--source-dir", type=Path)
    parser.add_argument("--snapshot-date", type=date.fromisoformat)
    parser.add_argument("--baseline-output", type=Path)
    parser.add_argument("--backend", choices=BACKENDS, default="smoke")
    parser.add_argument("--experiment", choices=EXPERIMENTS)
    parser.add_argument("--max-events", type=int, default=4)
    parser.add_argument("--model", help="Override the model ID for lm-eval")
    parser.add_argument("--output-format", choices=("json_schema", "json_object", "prompt"))
    parser.add_argument("--mind-train", type=Path)
    parser.add_argument("--mind-dev", type=Path)
    args = parser.parse_args()
    if args.command == "build-epoch-baseline":
        if args.source_dir is None or args.snapshot_date is None:
            parser.error("build-epoch-baseline requires --source-dir and --snapshot-date")
        serialized = stable_json(build_baseline(args.source_dir, args.snapshot_date))
        if args.baseline_output:
            atomic_text(args.baseline_output, serialized)
        else:
            print(serialized, end="")
        return 0
    if args.command == "memory-eval":
        result = run_memory_evaluation(Ledger(args.state, args.output), args.at or clock(), load_memory_cases())
        print(stable_json(result), end="")
        return 0
    settings = read_json(ROOT / "config" / "settings.json")
    prompts = read_json(ROOT / "config" / "prompts.json")
    settings["examples"] = read_json(ROOT / "reviews" / "examples.json")
    settings["datasets"] = read_json(ROOT / "config" / "datasets.json")
    settings["epoch_ai_baseline"] = read_json(ROOT / "config" / "epoch_ai_baseline.json")
    train = args.mind_train or os.environ.get("ADAM_MIND_TRAIN")
    dev = args.mind_dev or os.environ.get("ADAM_MIND_DEV")
    if train and dev:
        settings["mind_archives"] = (Path(train), Path(dev))
    elif args.command == "mind-eval" or (args.command == "collect" and (train or dev)):
        parser.error("Provide both MIND-small archives with ADAM_MIND_TRAIN and ADAM_MIND_DEV")
    validate_registry(settings["datasets"])
    decisions = read_json(ROOT / "reviews" / "resolutions.json")
    ledger = Ledger(args.state, args.output)
    try:
        model = ModelClient(settings, prompts) if args.command in {"analyze", "self-check"} else None
    except ModelError as error:
        parser.exit(1, f"ADAM: {error}\n")
    now = args.at or clock()
    pipeline = Pipeline(ledger, settings, prompts, model, decisions, clock=None if args.at else clock)
    commands = {"collect": pipeline.collect, "analyze": pipeline.analyze,
                "evaluate": pipeline.evaluate, "self-check": pipeline.self_check}
    if args.command == "report":
        write_report(ledger)
    elif args.command == "propose-examples":
        try:
            result = propose(ledger, settings["examples"])
        except ValueError as error:
            parser.exit(1, f"propose-examples: {error}\n")
        if result["entries"]:
            target = args.examples_output or ROOT / "reviews" / "examples.json"
            atomic_text(target, json.dumps(settings["examples"] + result["entries"],
                                           ensure_ascii=False, indent=2) + "\n")
        sys.stdout.reconfigure(encoding="utf-8")
        print(render_proposal(result), end="")
    elif args.command == "forecast-experiment":
        if args.experiment is None or not 1 <= args.max_events <= 200:
            parser.error("forecast-experiment requires --experiment and 1 to 200 --max-events")
        try:
            result = run_experiment(ledger, args.experiment, settings, prompts, now, limit=args.max_events)
        except (ModelError, ValueError) as error:
            parser.exit(1, f"forecast-experiment: {error}\n")
        print(stable_json(result), end="")
    elif args.command == "mind-eval":
        try:
            result = run_mind(ledger, *settings["mind_archives"], now)
        except MindError as error:
            parser.exit(1, f"MIND: {error}\n")
        print(stable_json(result), end="")
    elif args.command == "lm-eval":
        try:
            result = run_harness(ledger, args.backend, settings, prompts, now,
                                 model=args.model, output_format=args.output_format)
        except (HarnessError, ModelError) as error:
            parser.exit(1, f"lm-eval: {error}\n")
        print(stable_json(result), end="")
    elif args.command == "collect-datasets":
        collect_datasets(ledger, settings["datasets"], now)
    elif args.command in {"validate", "benchmark"}:
        if args.command == "validate":
            load_cases(ROOT / "evals" / "adam_evidence.jsonl")
            load_memory_cases()
        if args.command == "validate" and args.source_dir:
            saved = settings["epoch_ai_baseline"]
            reproduced = build_baseline(args.source_dir, date.fromisoformat(saved["snapshot_date"]))
            if saved != reproduced:
                raise ValueError("Epoch AI snapshot differs from the supplied CSVs")
        forecasts = {item["id"]: item for item in ledger.records("forecasts")}
        resolution_decisions(decisions, forecasts, settings, now)
        cases = verified_cases(ledger, settings["examples"])
        if args.command == "benchmark":
            if not (args.candidate_prompts or args.candidate_settings):
                parser.error("benchmark requires --candidate-prompts or --candidate-settings")
            candidate_settings = read_json(args.candidate_settings) if args.candidate_settings else settings
            candidate_prompts = read_json(args.candidate_prompts) if args.candidate_prompts else prompts
            model_settings = {**settings, "max_calls": len(cases)}
            candidate_settings = {**candidate_settings, "max_calls": len(cases)}
            try:
                current = ModelClient(model_settings, prompts)
                candidate = ModelClient(candidate_settings, candidate_prompts, runtime=args.candidate_settings is None)
            except ModelError as error:
                parser.exit(1, f"benchmark: {error}\n")
            result = benchmark(cases, current, candidate, settings["minimum_examples"])
            print(stable_json(result), end="")
            return 0 if result["candidate_passes"] else 1
    else:
        commands[args.command](now)
        record_usage(ledger, model, now)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
