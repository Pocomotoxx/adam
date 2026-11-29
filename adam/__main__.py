import argparse
from datetime import UTC, datetime
from pathlib import Path

from .core import ROOT, Ledger, instant, read_json, stable_json
from .datasets import collect_datasets, validate_registry
from .evaluation import resolution_decisions
from .learning import benchmark, verified_cases
from .model import OpenAIModel
from .pipeline import Pipeline
from .report import write_report


def clock():
    return datetime.now(UTC)


def main():
    parser = argparse.ArgumentParser(description="ADAM hírelemzés és előrejelzés")
    parser.add_argument("command", choices=("collect", "collect-datasets", "analyze", "evaluate", "self-check",
                                            "report", "validate", "benchmark"))
    parser.add_argument("--state", type=Path, default=Path(".adam-local"))
    parser.add_argument("--output", type=Path)
    parser.add_argument("--at", type=instant, help="Szimulált idő (ISO 8601 időzónával)")
    parser.add_argument("--candidate-prompts", type=Path)
    parser.add_argument("--candidate-settings", type=Path)
    args = parser.parse_args()
    settings = read_json(ROOT / "config" / "settings.json")
    prompts = read_json(ROOT / "config" / "prompts.json")
    settings["examples"] = read_json(ROOT / "reviews" / "examples.json")
    settings["datasets"] = read_json(ROOT / "config" / "datasets.json")
    validate_registry(settings["datasets"])
    decisions = read_json(ROOT / "reviews" / "resolutions.json")
    ledger = Ledger(args.state, args.output)
    model = OpenAIModel(settings, prompts)
    now = args.at or clock()
    pipeline = Pipeline(ledger, settings, prompts, model, decisions, clock=None if args.at else clock)
    commands = {"collect": pipeline.collect, "analyze": pipeline.analyze,
                "evaluate": pipeline.evaluate, "self-check": pipeline.self_check}
    if args.command == "report":
        write_report(ledger)
    elif args.command == "collect-datasets":
        collect_datasets(ledger, settings["datasets"], now)
    elif args.command in {"validate", "benchmark"}:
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
            result = benchmark(cases, OpenAIModel(model_settings, prompts),
                               OpenAIModel(candidate_settings, candidate_prompts), settings["minimum_examples"])
            print(stable_json(result), end="")
            return 0 if result["candidate_passes"] else 1
    else:
        commands[args.command](now)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
