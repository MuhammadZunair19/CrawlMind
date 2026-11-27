"""Reproducible recovery evaluation on labelled development and held-out fixtures."""

import argparse
import asyncio
import json
import platform
from pathlib import Path
from statistics import mean, median, quantiles
from time import perf_counter
from typing import Any

import httpx

from crawlmind.ai.ollama import OllamaProvider
from crawlmind.ai.provider import AIError
from crawlmind.config import Settings
from crawlmind.jobs.schemas import FieldFormat, JobExecutionConfiguration
from crawlmind.recovery.ai import propose_ai
from crawlmind.recovery.dom import Document, inspect_page
from crawlmind.recovery.engine import Ranking, eligible_changes, rank_candidates
from crawlmind.scraping.models import ExtractionField, ExtractionSchema, ValueType

SCHEMA = ExtractionSchema(
    fields=[
        ExtractionField(name="title", selector=".product-name"),
        ExtractionField(
            name="current_price", selector=".product-price", value_type=ValueType.NUMBER
        ),
        ExtractionField(
            name="availability", selector=".availability", value_type=ValueType.BOOLEAN
        ),
    ]
)
CONFIG = JobExecutionConfiguration(
    record_container=".product",
    identity_fields=["title"],
    field_formats={"current_price": FieldFormat.MONEY},
)
FIELDS = [field.name for field in SCHEMA.fields]
_URL = "https://example.com/catalog"


def _rate(numerator: int, denominator: int) -> float | None:
    return round(numerator / denominator, 6) if denominator else None


def _rows(page: Any) -> list[list[Any]]:
    return [[row[field] for field in FIELDS] for row in page.records]


def metrics(rows: list[dict[str, Any]], strategy: str) -> dict[str, Any]:
    eligible = [row for row in rows if row["eligible"]]
    recoverable = [row for row in rows if row["recoverable"]]
    rejection = [row for row in rows if row["ambiguous"]]
    tp = fp = expected = exact = all_records = 0
    for row in rows:
        wanted = row["expected"]
        actual = row[strategy]
        expected += sum(value is not None for record in wanted for value in record)
        all_records += len(wanted)
        for index, record in enumerate(actual):
            truth = wanted[index] if index < len(wanted) else [None] * len(FIELDS)
            exact += int(index < len(wanted) and record == truth)
            for got, want in zip(record, truth, strict=True):
                tp += int(got is not None and got == want)
                fp += int(got is not None and got != want)
    return {
        "case_exact_match": _rate(sum(row[strategy] == row["expected"] for row in rows), len(rows)),
        "field_precision": _rate(tp, tp + fp),
        "field_recall": _rate(tp, expected),
        "exact_record_match": _rate(exact, all_records),
        "eligible_cases": len(eligible),
        "recoverable_cases": len(recoverable),
        "validated_fixture_recovery": _rate(
            sum(row[strategy] == row["expected"] for row in recoverable), len(recoverable)
        ),
        "ambiguity_abstention": _rate(sum(not row[strategy] for row in rejection), len(rejection)),
    }


async def evaluate(path: Path, settings: Settings, live_cases: int) -> dict[str, Any]:
    dataset = json.loads(path.read_text(encoding="utf-8"))
    reference = inspect_page(
        Document(dataset["reference"], _URL), SCHEMA, CONFIG.field_formats, CONFIG.record_container
    )
    assert reference.profile is not None
    history = [reference.profile]
    rows = []
    durations = []
    live_metadata = None
    async with httpx.AsyncClient(
        trust_env=False, timeout=httpx.Timeout(settings.ai_timeout_seconds, connect=3)
    ) as client:
        provider = OllamaProvider(settings, client)
        for case in dataset["cases"]:
            source = case.get("html", dataset["reference"])
            document = Document(source, _URL)
            original = inspect_page(
                document, SCHEMA, CONFIG.field_formats, CONFIG.record_container, reference.profile
            )
            started = perf_counter()
            diagnostic = eligible_changes(document, original, SCHEMA, CONFIG, history)
            candidates = (
                rank_candidates(SCHEMA, CONFIG, [document], history, diagnostic, 6)
                if diagnostic.eligible
                else Ranking([], 0, False)
            )
            elapsed = (perf_counter() - started) * 1000
            if diagnostic.eligible:
                durations.append(elapsed)
            fixed = _rows(original) if not original.issues else []
            deterministic = fixed
            if candidates.candidates and not candidates.ambiguous:
                chosen = candidates.candidates[0]
                deterministic = _rows(
                    inspect_page(
                        document, chosen.schema, CONFIG.field_formats, chosen.plan.container
                    )
                )
            row = {
                "name": case["name"],
                "eligible": case["eligible"],
                "recoverable": case["recoverable"],
                "ambiguous": case.get("ambiguous", False),
                "detected": diagnostic.eligible,
                "expected": case["expected"],
                "fixed": fixed,
                "deterministic": deterministic,
                "candidate_generated": bool(candidates.candidates),
                "ambiguous_result": candidates.ambiguous,
            }
            if diagnostic.eligible and live_cases > 0:
                live_cases -= 1
                inference = perf_counter()
                usage_before = provider.usage.calls
                try:
                    model = await provider.inspect()
                    live_metadata = model.model_dump(mode="json")
                    proposals = await propose_ai(
                        provider,
                        settings,
                        source,
                        SCHEMA,
                        diagnostic,
                        history,
                        [],
                        CONFIG.record_container,
                    )
                    acceptable = rank_candidates(
                        SCHEMA,
                        CONFIG,
                        [document],
                        history,
                        diagnostic,
                        6,
                        proposals,
                        only_extra=True,
                    )
                    ai_rows = []
                    if acceptable.candidates and not acceptable.ambiguous:
                        chosen = acceptable.candidates[0]
                        ai_rows = _rows(
                            inspect_page(
                                document, chosen.schema, CONFIG.field_formats, chosen.plan.container
                            )
                        )
                    row.update(
                        {
                            "ai": ai_rows,
                            "hybrid": deterministic or ai_rows if not candidates.ambiguous else [],
                            "ai_candidates": len(proposals),
                            "ai_validated": len(acceptable.candidates),
                        }
                    )
                except AIError as exc:
                    row.update({"ai": [], "hybrid": deterministic, "ai_error": exc.code})
                row["ai_ms"] = round((perf_counter() - inference) * 1000, 2)
                row["ai_calls"] = provider.usage.calls - usage_before
            rows.append(row)
    positives = sum(row["detected"] and row["eligible"] for row in rows)
    positives_truth = sum(row["eligible"] for row in rows)
    sampled = [row for row in rows if "ai" in row]
    return {
        "dataset": path.name,
        "cases": len(rows),
        "hardware": platform.processor(),
        "system": platform.platform(),
        "detection_precision": _rate(positives, sum(row["detected"] for row in rows)),
        "detection_recall": _rate(positives, positives_truth),
        "candidate_generation_rate": _rate(
            sum(row["candidate_generated"] and row["eligible"] for row in rows), positives_truth
        ),
        "unchanged_regression_rate": _rate(
            sum(
                row["fixed"] == row["expected"] and row["deterministic"] != row["expected"]
                for row in rows
            ),
            sum(row["fixed"] == row["expected"] for row in rows),
        ),
        "deterministic_recovery_ms": {
            "mean": round(mean(durations), 3),
            "median": round(median(durations), 3),
            "p95": round(quantiles(durations, n=20, method="inclusive")[-1], 3)
            if len(durations) > 1
            else None,
        }
        if durations
        else None,
        "fixed": metrics(rows, "fixed"),
        "deterministic": metrics(rows, "deterministic"),
        "without_ai": sum(
            row["recoverable"] and row["deterministic"] == row["expected"] for row in rows
        ),
        "automatic_promotions": 0,
        "automatic_promotion_precision": None,
        "false_promotion_rate": None,
        "automatic_promotion_note": "single-page cases are ineligible for automatic promotion",
        "live_model": live_metadata,
        "live_cases": len(sampled),
        "ai": metrics(sampled, "ai") if sampled else None,
        "hybrid": metrics(sampled, "hybrid") if sampled else None,
        "mean_llm_calls": mean(row["ai_calls"] for row in sampled) if sampled else None,
        "mean_live_ai_ms": round(mean(row["ai_ms"] for row in sampled), 2) if sampled else None,
        "cases_detail": [
            {
                key: value
                for key, value in row.items()
                if key not in {"expected", "fixed", "deterministic", "ai", "hybrid"}
            }
            for row in rows
        ],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, default=Path("tests/fixtures/phase5/held_out.json"))
    parser.add_argument("--live-cases", type=int, default=0, choices=range(0, 9))
    args = parser.parse_args()
    settings = Settings()
    if args.live_cases and not settings.ai_enabled:
        parser.error("set CRAWLMIND_AI_ENABLED=true for live inference")
    print(json.dumps(asyncio.run(evaluate(args.dataset, settings, args.live_cases)), indent=2))


if __name__ == "__main__":
    main()
