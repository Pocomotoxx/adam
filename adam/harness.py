import hashlib
import json
import math
import os
from collections import Counter
from importlib.metadata import PackageNotFoundError, version

from .core import ROOT, identifier, stable_json, timestamp
from .model import LIGHTNING_MODEL, POLICY, PROVIDERS, SCHEMAS, ModelClient

TASK = "adam_evidence"
CASES = ROOT / "evals" / f"{TASK}.jsonl"
LABELS = {"A", "B", "C"}
MAX_CASES = 24
OUTPUT_TOKENS = 512
TASK_VERSION = 1
SEED = 42
TEMPLATE = "Bizonyíték:\n{{evidence}}\n\nÁllítás:\n{{claim}}"
BACKENDS = ("smoke", "configured", "lightning", *PROVIDERS)


class HarnessError(ValueError):
    pass


def load_cases(path):
    data = path.read_bytes()
    cases = [json.loads(line) for line in data.decode("utf-8").splitlines() if line.strip()]
    ids = set()
    labels = Counter()
    for case in cases:
        if (not isinstance(case, dict) or set(case) != {"id", "evidence", "claim", "answer"}
                or not all(isinstance(value, str) and value.strip() for value in case.values())
                or case["id"] in ids or case["answer"] not in LABELS
                or len(case["evidence"]) + len(case["claim"]) > 4000):
            raise HarnessError("Invalid or duplicate evidence benchmark case")
        ids.add(case["id"])
        labels[case["answer"]] += 1
    if len(cases) > MAX_CASES or set(labels) != LABELS or len(set(labels.values())) != 1:
        raise HarnessError("Evidence benchmark must be balanced and fit the request budget")
    return hashlib.sha256(data).hexdigest(), len(cases)


def task_config(path):
    return {
        "task": TASK, "dataset_path": "json",
        "dataset_kwargs": {"data_files": {"test": str(path.resolve())}},
        "test_split": "test", "output_type": "generate_until",
        "doc_to_text": TEMPLATE, "doc_to_target": "{{answer}}",
        "num_fewshot": 0, "repeats": 1,
        "metric_list": [{"metric": "exact_match", "aggregation": "mean", "higher_is_better": True}],
        "metadata": {"version": TASK_VERSION},
    }


def provider_backend(client):
    from lm_eval.api.model import LM

    class ADAMProvider(LM):
        def generate_until(self, requests):
            return [client.call("harness_evidence", {"case": request.args[0]})["answer"]
                    for request in requests]

        def loglikelihood(self, requests):
            raise NotImplementedError("The ADAM evidence task uses generated labels")

        def loglikelihood_rolling(self, requests):
            raise NotImplementedError("The ADAM evidence task uses generated labels")

    return ADAMProvider()


def summarize_result(results, expected):
    try:
        score = float(results["results"][TASK]["exact_match,none"])
        counts = results["n-samples"][TASK]
        executed = counts["effective"]
        total = counts["original"]
        fewshot = results["n-shot"][TASK]
    except (KeyError, TypeError, ValueError, OverflowError) as error:
        raise HarnessError("Evaluation did not return the expected metric and sample counts") from error
    if executed != expected or total != expected or fewshot != 0 or not math.isfinite(score) or not 0 <= score <= 1:
        raise HarnessError("Evaluation produced an incomplete or invalid score")
    return {"exact_match": score, "samples": expected}


def run_harness(ledger, backend, settings, prompts, now, dataset=CASES, *, model=None, output_format=None):
    if backend not in BACKENDS:
        raise HarnessError("Unknown model backend")
    if backend == "lightning":
        if model or output_format:
            raise HarnessError("Use the nvidia-nim backend to override the Lightning preset")
        backend, model, output_format = "nvidia-nim", LIGHTNING_MODEL, "prompt"
    checksum, count = load_cases(dataset)
    client = None
    if backend != "smoke":
        client = ModelClient({**settings, "max_calls": count, "max_output_tokens": OUTPUT_TOKENS},
                             prompts, provider=None if backend == "configured" else backend,
                             model=model, output_format=output_format)
        if not client.api_key:
            raise HarnessError(f"{client.key_name} is required for the {client.provider} backend")
    try:
        harness_version = version("lm-eval")
    except PackageNotFoundError:
        raise HarnessError("Install the optional requirements-harness.txt dependencies first") from None
    from lm_eval import simple_evaluate
    from lm_eval.tasks import TaskManager

    engine = provider_backend(client) if client else "dummy"
    config = task_config(dataset)
    results = simple_evaluate(
        model=engine, tasks=[config], task_manager=TaskManager(include_defaults=False),
        num_fewshot=0, batch_size=1, log_samples=False, bootstrap_iters=0,
        random_seed=SEED, numpy_random_seed=SEED, torch_random_seed=SEED, fewshot_random_seed=SEED,
    )
    protocol = [TASK_VERSION, TEMPLATE, config["metric_list"]]
    if client:
        protocol.extend([POLICY, prompts["harness_evidence"], OUTPUT_TOKENS, client.output_format])
        params = client.parameters("harness_evidence", "", "", SCHEMAS["harness_evidence"])
        if "chat_template_kwargs" in params:
            protocol.append(params["chat_template_kwargs"])
    record = {
        **summarize_result(results, count), "task": TASK, "task_version": TASK_VERSION,
        "dataset_sha256": checksum, "protocol_sha256": hashlib.sha256(stable_json(protocol).encode()).hexdigest(),
        "harness_version": harness_version, "backend": client.provider if client else "smoke",
        "model": client.name if client else "lm-eval dummy",
        "output_format": client.output_format if client else None,
        "started_at": timestamp(now), "seed": SEED, "fewshot": 0,
        "source_commit": os.environ.get("GITHUB_SHA"), "workflow_run": os.environ.get("GITHUB_RUN_ID"),
    }
    key = identifier(record)
    ledger.put("lm-evaluations", key, record)
    return {**record, "id": key}
