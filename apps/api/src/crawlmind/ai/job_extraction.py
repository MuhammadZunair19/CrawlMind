"""Run the local extraction workflow on pages fetched by the existing job crawler."""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import asdict
from time import perf_counter
from typing import Any

import httpx
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from crawlmind.ai.ollama import OllamaProvider
from crawlmind.ai.operations import inference_slot, run_cancellable
from crawlmind.ai.prompts import EXTRACTION
from crawlmind.ai.provider import AIError
from crawlmind.ai.schemas import ExtractionRequest, SchemaProposal
from crawlmind.ai.workflow import ExtractionWorkflow
from crawlmind.config import Settings
from crawlmind.database.models import AIOperation, ScrapingRun, utc_now
from crawlmind.jobs.schemas import JobExecutionConfiguration
from crawlmind.scraping.models import CrawlResult, ExtractionSchema, FieldEvidence, ScrapeResult


class JobAIExtraction:
    def __init__(
        self, settings: Settings, config: JobExecutionConfiguration, schema: ExtractionSchema
    ) -> None:
        self.settings = settings
        self.config = config
        self.schema = schema
        self.started = utc_now()
        self.clock = perf_counter()
        self.result: dict[str, Any] = {"model_calls": 0, "fallback_pages": 0}
        self.usage: dict[str, Any] | None = None
        self.validation: dict[str, Any] | None = None
        self.model_version: str | None = None

    async def apply(
        self,
        crawl: CrawlResult,
        sessions: async_sessionmaker[AsyncSession],
        cancellation: Callable[[], Awaitable[bool]],
    ) -> CrawlResult:
        config = self.config
        schema_proposal = SchemaProposal.model_validate(
            {
                "fields": [
                    {
                        "name": f.name,
                        "data_type": f.value_type,
                        "multiple": f.multiple,
                        "required": f.required,
                        "description": f.description or f.name,
                        "format": config.field_formats.get(f.name),
                    }
                    for f in self.schema.fields
                ]
            }
        )
        settings = self.settings
        pages: list[ScrapeResult] = []
        errors = dict(crawl.errors)
        async with httpx.AsyncClient(
            trust_env=False, timeout=httpx.Timeout(settings.ai_timeout_seconds, connect=3)
        ) as client:
            provider = OllamaProvider(settings, client) if settings.ai_enabled else None
            workflow = ExtractionWorkflow(settings, provider)

            async def process() -> None:
                async with inference_slot(sessions, settings):
                    for page in crawl.pages:
                        request = ExtractionRequest.model_validate(
                            {
                                "url": page.final_url,
                                "strategy": config.extraction_strategy,
                                "schema_proposal": schema_proposal,
                                "extraction_schema": self.schema,
                                "ai_fields": config.ai_fields,
                                "allow_fallback": config.ai_allow_fallback,
                            }
                        )
                        completed_before = provider.usage.completed_calls if provider else 0
                        try:
                            result = await workflow.extract(request, page.html, page.final_url)
                        except AIError as exc:
                            if not pages:
                                raise
                            errors[page.final_url] = exc.code
                            if len(self.result.setdefault("page_errors", [])) < 20:
                                self.result["page_errors"].append(exc.code)
                            continue
                        for row in result["records"]:
                            if row["required_missing"]:
                                errors[page.final_url] = "ai_required_fields_missing"
                                continue
                            if config.extraction_strategy == "ai" and not (
                                provider and provider.usage.completed_calls > completed_before
                            ):
                                errors[page.final_url] = "ai_no_inference"
                                continue
                            self.result["fallback_pages"] += int(row["fallback"])
                            pages.append(
                                page.model_copy(
                                    update={
                                        "data": row["data"],
                                        "evidence": {
                                            name: [FieldEvidence.model_validate(e) for e in values]
                                            for name, values in row["evidence"].items()
                                        },
                                    }
                                )
                            )

            try:
                async with asyncio.timeout(settings.ai_timeout_seconds):
                    await run_cancellable(
                        process(), cancellation, settings.cancellation_polling_interval_seconds
                    )
            except TimeoutError as exc:
                raise AIError("ai_timeout", "Job AI extraction exceeded its deadline") from exc
            finally:
                self.result["model_calls"] = workflow.calls
                self.validation = asdict(workflow.metrics)
                if provider is not None:
                    self.usage = provider.usage.model_dump()
                    self.model_version = provider.model.digest if provider.model else None
        if crawl.pages and not pages:
            raise AIError(
                "ai_required_fields_missing", "No page had valid required extraction fields"
            )
        return CrawlResult(pages=pages, errors=errors)

    def audit(self, run: ScrapingRun, status: str, error: AIError | None = None) -> AIOperation:
        return AIOperation(
            run_id=run.id,
            job_id=run.job_id,
            operation_type="job_extract",
            status=status,
            provider="ollama",
            model_identifier=self.settings.ollama_model,
            model_version=self.model_version,
            prompt_name=EXTRACTION.name,
            prompt_version=EXTRACTION.version,
            correlation_id=run.correlation_id,
            generation=run.execution_generation,
            started_at=self.started,
            finished_at=utc_now(),
            duration_ms=int((perf_counter() - self.clock) * 1000),
            result=self.result,
            usage=self.usage,
            validation=self.validation,
            error_code=error.code if error else None,
            error_message=str(error) if error else None,
        )
