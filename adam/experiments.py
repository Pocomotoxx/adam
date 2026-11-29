import os
from collections import Counter, defaultdict

from .core import identifier, instant, timestamp
from .learning import score_benchmark, verified_cases
from .memory import prior_analyses, recall
from .model import LIGHTNING_MODEL, ModelClient, ModelError, probabilities, public_text

EXPERIMENTS = ("lightning", "memory", "memory-tfidf", "pair")
VERSION = "1.0"


def select_holdout(cases, experiment, limit):
    events = defaultdict(list)
    for forecast, evaluation, example in cases:
        if example["purpose"] == "holdout":
            events[forecast["id"]].append((forecast, evaluation, example))
    for rows in events.values():
        if len({row[2].get("challenging", False) for row in rows}) != 1:
            raise ValueError("All holdout horizons for an event need the same challenging flag")
    eligible = [rows for rows in events.values()
                if experiment != "pair" or rows[0][2].get("challenging", False)]
    eligible.sort(key=lambda rows: (instant(rows[0][0]["issued_at"]), rows[0][0]["id"]), reverse=True)
    return [row for rows in eligible[:limit] for row in rows], len(eligible)


class Replay:
    def __init__(self, ledger, experiment, current, candidate):
        self.ledger = ledger
        self.experiment = experiment
        self.current = current
        self.candidate = candidate
        self.calls = Counter()
        self.errors = Counter()
        self.memory = Counter()

    def request(self, arm, role, context):
        model = self.current if arm == "incumbent" else self.candidate
        before = model.calls
        try:
            answer = model.call(role, context)
            if role == "benchmark_judge":
                return answer["winner"]
            if answer["abstain"]:
                return None
            result = {"probabilities": probabilities(answer["probabilities"])}
            if role != "benchmark":
                result["rationale"] = public_text(answer["rationale"], 500)
                result["counterargument"] = public_text(answer["counterargument"], 500)
            return result
        except ModelError as error:
            self.errors[f"{arm}:{error}"] += 1
        except ValueError:
            self.errors[f"{arm}:invalid_forecast"] += 1
        finally:
            self.calls[arm] += model.calls - before
        return None

    def compare_pair(self, context):
        first = self.request("incumbent", "benchmark_candidate", context)
        second = self.request("candidate", "benchmark_alternative", context)
        if not (first or second):
            return first, None
        forward = self.request("candidate", "benchmark_judge", {**context, "A": first, "B": second})
        reverse = self.request("candidate", "benchmark_judge", {**context, "A": second, "B": first})
        winner = {("A", "B"): first, ("B", "A"): second}.get((forward, reverse))
        return first, winner

    def predict(self, forecast, context):
        as_of = instant(context["as_of"])
        previous = {**context, "prior_analyses": prior_analyses(self.ledger, forecast, as_of)}
        if self.experiment == "pair":
            first, second = self.compare_pair(previous)
        else:
            candidate_context = previous
            if self.experiment in {"memory", "memory-tfidf"}:
                ranker = "tfidf" if self.experiment == "memory-tfidf" else "word_overlap"
                entries = recall(self.ledger, forecast, as_of, ranker=ranker)
                self.memory["events_with_memory"] += bool(entries)
                self.memory["observations"] += sum(item["kind"] == "observation" for item in entries)
                self.memory["verified_outcomes"] += sum(item["kind"] == "verified_outcome" for item in entries)
                candidate_context = {**context, "ledger_memory": entries}
                if self.experiment == "memory-tfidf":
                    previous = {**context, "ledger_memory": recall(self.ledger, forecast, as_of)}
            first = self.request("incumbent", "benchmark", previous)
            second = self.request("candidate", "benchmark", candidate_context)
        return {arm: result["probabilities"] for arm, result in (("incumbent", first), ("candidate", second))
                if result is not None}


def run_experiment(ledger, experiment, settings, prompts, now, *, limit=4, model_factory=ModelClient):
    cases = verified_cases(ledger, settings["examples"], as_of=now)
    holdout, eligible = select_holdout(cases, experiment, limit)
    result = {
        "experiment": experiment, "experiment_version": VERSION, "started_at": timestamp(now),
        "prompt_version": prompts["version"], "prompt_digest": identifier(prompts),
        "source_commit": os.environ.get("GITHUB_SHA"), "workflow_run": os.environ.get("GITHUB_RUN_ID"),
        "eligible_events": eligible, "events": len({row[0]["id"] for row in holdout}),
        "holdout_digest": identifier(sorted((row[1]["id"], row[2]["evidence_at_issue"]) for row in holdout)),
        "state": "no_holdout", "api_calls": {"incumbent": 0, "candidate": 0, "total": 0},
    }
    if holdout:
        calls_per_event = 4 if experiment == "pair" else 2
        model_settings = {**settings, "max_calls": calls_per_event * result["events"]}
        current = model_factory(model_settings, prompts)
        candidate = (model_factory(model_settings, prompts, provider="nvidia-nim", model=LIGHTNING_MODEL,
                                   output_format="prompt", runtime=False)
                     if experiment == "lightning" else current)
        models = {"incumbent": current, "candidate": candidate}
        result["models"] = {arm: {"provider": model.provider, "id": model.name, "output_format": model.output_format}
                            for arm, model in models.items()}
        missing = sorted({model.key_name for model in models.values() if not model.api_key})
        result["missing_keys"] = missing
        replay = Replay(ledger, experiment, current, candidate)
        predict = replay.predict if not missing else lambda forecast, context: {}
        result.update(score_benchmark(cases, predict, settings["minimum_examples"], holdout=holdout,
                                      use_proposal_time=True))
        result["state"] = "missing_api_key" if missing else "partial" if replay.errors else "complete"
        result["api_calls"] = {**{arm: replay.calls[arm] for arm in models}, "total": sum(replay.calls.values())}
        result["api_errors"] = dict(replay.errors)
        if experiment in {"memory", "memory-tfidf"}:
            result["memory"] = dict(replay.memory)
    key = identifier(result)
    ledger.put("forecast-experiments", key, result)
    return ledger.get("forecast-experiments", key)
