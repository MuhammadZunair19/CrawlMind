"""Reproducible fixture evaluation with explicitly selected local inference."""

import argparse
import asyncio
import json
import math
import platform
from dataclasses import dataclass
from pathlib import Path
from statistics import mean
from time import perf_counter
from typing import Any

import httpx

from crawlmind.ai.embeddings import LocalEmbeddings
from crawlmind.ai.ollama import OllamaProvider
from crawlmind.ai.prompts import PROMPTS
from crawlmind.ai.provider import AIError
from crawlmind.ai.schemas import ExtractionRequest, Strategy
from crawlmind.ai.workflow import ExtractionWorkflow
from crawlmind.config import Settings, get_settings

_URL = "https://example.com/fixture"
_FIELD_KEYS = {"name", "description", "data_type", "format", "multiple", "required"}
_SELECTOR_KEYS = {"name", "selector", "selector_kind", "attribute", "multiple", "required"}


@dataclass(slots=True)
class Scores:
    true_positive: int = 0
    false_positive: int = 0
    false_negative: int = 0
    exact: int = 0
    total: int = 0
    required_present: int = 0
    required_total: int = 0
    valid: int = 0
    proposed: int = 0
    rejected: int = 0
    negative_fields: int = 0
    correct_absences: int = 0

    def score(self, expected: dict[str, Any], actual: dict[str, Any], required: set[str]) -> None:
        self.total += 1
        self.exact += int(expected == actual)
        for key in expected.keys() | actual.keys():
            want, got = expected.get(key), actual.get(key)
            if key in required:
                self.required_total += 1
                self.required_present += int(got is not None)
            if want is None:
                self.negative_fields += 1
                self.correct_absences += int(got is None)
            if want is not None and got == want:
                self.true_positive += 1
            elif got != want:
                self.false_positive += int(got is not None)
                self.false_negative += int(want is not None)

    def summary(self) -> dict[str, float | int | None]:
        def ratio(numerator: int, denominator: int) -> float | None:
            return round(numerator / denominator, 6) if denominator else None

        tp, fp, fn = self.true_positive, self.false_positive, self.false_negative
        return {
            "precision": ratio(tp, tp + fp),
            "recall": ratio(tp, tp + fn),
            "f1": ratio(2 * tp, 2 * tp + fp + fn),
            "exact_record_match": ratio(self.exact, self.total),
            "required_completeness": ratio(self.required_present, self.required_total),
            "schema_validity": ratio(self.valid, self.total),
            "grounding_rate": ratio(self.proposed - self.rejected, self.proposed),
            "negative_field_rejection": ratio(self.correct_absences, self.negative_fields),
            "records": self.total,
            "grounding_candidates": self.proposed,
        }


def fixture_request(case: dict[str, Any], strategy: Strategy) -> ExtractionRequest:
    fields = case["fields"]
    request: dict[str, Any] = {
        "url": _URL,
        "strategy": strategy,
        "record_container": case.get("container"),
        "schema_proposal": {
            "fields": [
                {
                    "description": f["name"],
                    "data_type": "string",
                    "required": True,
                    **{k: v for k, v in f.items() if k in _FIELD_KEYS},
                }
                for f in fields
            ]
        },
    }
    if strategy != Strategy.AI:
        request["extraction_schema"] = {
            "fields": [
                {
                    "value_type": f.get("data_type", "string"),
                    **{k: v for k, v in f.items() if k in _SELECTOR_KEYS},
                }
                for f in fields
            ]
        }
    if strategy == Strategy.HYBRID:
        request["ai_fields"] = [f["name"] for f in fields]
    return ExtractionRequest.model_validate(request)


async def evaluation(path: Path, settings: Settings, strategies: list[Strategy]) -> dict[str, Any]:
    dataset = json.loads(path.read_text(encoding="utf-8"))
    report: dict[str, Any] = {
        "hardware": platform.platform(),
        "cpu": platform.processor(),
        "dataset_cases": len(dataset),
        "prompts": {name: p.version for name, p in PROMPTS.items()},
        "settings": {
            "context_tokens": settings.ai_max_context_tokens,
            "output_tokens": settings.ai_max_output_tokens,
            "temperature": settings.ai_temperature,
            "max_calls": settings.ai_max_calls,
        },
        "strategies": {},
    }
    for strategy in strategies:
        scores = Scores()
        elapsed: list[float] = []
        provider_ms: list[int] = []
        errors: dict[str, str] = {}
        for case in dataset:
            started = perf_counter()
            async with httpx.AsyncClient(
                trust_env=False, timeout=httpx.Timeout(settings.ai_timeout_seconds, connect=3)
            ) as client:
                provider = (
                    OllamaProvider(settings, client) if strategy != Strategy.DETERMINISTIC else None
                )
                workflow = ExtractionWorkflow(settings, provider)
                payload = fixture_request(case, strategy)
                rows: list[dict[str, Any]] = []
                try:
                    result = await workflow.extract(payload, case["html"], _URL)
                    rows = result["records"]
                except (AIError, TimeoutError) as exc:
                    errors[case["name"]] = exc.code if isinstance(exc, AIError) else "ai_timeout"
                if provider is not None and provider.model is not None:
                    report["model"] = provider.model.model_dump()
                    if provider.usage.calls:
                        provider_ms.append(provider.usage.inference_ms)
                elapsed.append((perf_counter() - started) * 1000)
                scores.proposed += workflow.metrics.proposals
                scores.rejected += workflow.metrics.rejected
                required = {f.name for f in payload.schema_proposal.fields if f.required}
                for truth, actual in zip(case["expected"], rows, strict=False):
                    scores.score(truth, actual["data"], required)
                    scores.valid += int(actual["validation_status"] == "valid")
                for truth in case["expected"][len(rows) :]:
                    scores.score(truth, {}, required)
                for actual in rows[len(case["expected"]) :]:
                    scores.score({}, actual["data"], required)
        report["strategies"][strategy.value] = {
            **scores.summary(),
            "mean_case_ms": round(mean(elapsed), 3),
            "mean_inference_ms": round(mean(provider_ms), 3) if provider_ms else None,
            "errors": errors,
        }
    return report


async def semantic_evaluation(settings: Settings) -> dict[str, Any]:
    titles = [
        "Apple iPhone 15 128GB Black",
        "iPhone 15 by Apple, Black, 128 GB",
        "Apple iPhone 15 256GB Black",
    ]
    started = perf_counter()
    provider = LocalEmbeddings(settings)
    vectors = []
    for title in titles:
        vectors.extend(await provider.encode([title]))
    similarities = [
        math.fsum(a * b for a, b in zip(vectors[0], vector, strict=True)) for vector in vectors[1:]
    ]
    accepted = [score >= settings.semantic_similarity_threshold for score in similarities]
    true_positives = int(accepted[0])
    false_positives = int(accepted[1])
    false_negatives = 1 - true_positives
    return {
        "model": settings.embedding_model,
        "revision": settings.embedding_model_version,
        "device": settings.embedding_device,
        "duration_ms": round((perf_counter() - started) * 1000, 2),
        "duplicate_similarity": similarities[0],
        "different_storage_similarity": similarities[1],
        "precision": true_positives / sum(accepted) if any(accepted) else None,
        "recall": true_positives,
        "f1": 2 * true_positives / (2 * true_positives + false_positives + false_negatives),
        "true_positives": true_positives,
        "false_positives": false_positives,
        "true_negatives": 1 - false_positives,
        "false_negatives": false_negatives,
        "false_positive_rate": false_positives,
        "threshold": settings.semantic_similarity_threshold,
    }


async def _main(args: argparse.Namespace) -> None:
    settings = get_settings()
    strategies = (
        [Strategy.DETERMINISTIC, Strategy.AI, Strategy.HYBRID]
        if args.local_ai
        else [Strategy.DETERMINISTIC]
    )
    if args.local_ai and not settings.ai_enabled:
        raise SystemExit("Enable local AI before requesting a live model benchmark")
    report = await evaluation(args.dataset, settings, strategies)
    if args.embeddings:
        report["semantic"] = await semantic_evaluation(settings)
    print(json.dumps(report, indent=2))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, default=Path("tests/fixtures/phase4/catalog.json"))
    parser.add_argument("--local-ai", action="store_true")
    parser.add_argument("--embeddings", action="store_true")
    asyncio.run(_main(parser.parse_args()))


if __name__ == "__main__":
    main()
