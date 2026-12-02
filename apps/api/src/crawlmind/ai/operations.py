"""Transactional AI admission, leased execution, cancellation and recovery."""

import asyncio
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager, suppress
from dataclasses import asdict, dataclass
from datetime import timedelta
from time import perf_counter
from typing import Any
from uuid import UUID

import httpx
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from crawlmind.ai.admission import admit_ai
from crawlmind.ai.embeddings import (
    LocalEmbeddings,
    PreparedEmbedding,
    prepare_embedding,
    similar_records,
    store_embedding,
)
from crawlmind.ai.ollama import OllamaProvider
from crawlmind.ai.prompts import EXTRACTION, SCHEMA, SELECTORS
from crawlmind.ai.provider import AIError
from crawlmind.ai.schemas import (
    EmbeddingRequest,
    ExtractionRequest,
    SchemaRequest,
    SelectorRequest,
    Strategy,
)
from crawlmind.ai.workflow import ExtractionWorkflow
from crawlmind.auth.ownership import lock_active_owner, owned_jobs, owner_enabled, owns_operation
from crawlmind.config import Settings
from crawlmind.database.models import AIOperation, ExtractedRecord, TaskOutbox, utc_now
from crawlmind.jobs.errors import ResourceNotFoundError
from crawlmind.jobs.schemas import JobExecutionConfiguration
from crawlmind.scraping.errors import ScrapingError
from crawlmind.scraping.models import ScrapeRequest, ScrapeResult

logger = logging.getLogger(__name__)
_ACTIVE = ("queued", "running")
_PROMPTS = {"schema": SCHEMA, "selectors": SELECTORS, "extract": EXTRACTION}
_SLOT_BASE = 47102810500


def add_operation_event(session: AsyncSession, operation: AIOperation) -> None:
    session.add(
        TaskOutbox(
            ai_operation_id=operation.id,
            event_type="execute_ai",
            status="pending",
            available_at=utc_now(),
            event_key=f"ai:{operation.id}:{operation.generation}",
            payload={"operation_id": str(operation.id), "generation": operation.generation},
        )
    )


def terminal(operation: AIOperation, status: str, error: AIError | None = None) -> None:
    operation.status = status
    operation.finished_at = utc_now()
    operation.lease_expires_at = None
    operation.request_data = None
    if operation.started_at is not None:
        operation.duration_ms = int(
            (operation.finished_at - operation.started_at).total_seconds() * 1000
        )
    if error is not None:
        operation.error_code = error.code
        operation.error_message = str(error)


@asynccontextmanager
async def inference_slot(
    sessions: async_sessionmaker[AsyncSession],
    settings: Settings,
) -> AsyncIterator[None]:
    """Pin a session-level advisory lock to an autocommit connection."""
    async with sessions() as session:
        connection = await session.connection(execution_options={"isolation_level": "AUTOCOMMIT"})
        lock = None
        try:
            while lock is None:
                for slot in range(settings.ai_max_concurrency):
                    key = _SLOT_BASE + slot
                    acquired = await connection.scalar(
                        text("SELECT pg_try_advisory_lock(:key)"), {"key": key}
                    )
                    if acquired:
                        lock = key
                        break
                if lock is None:
                    await asyncio.sleep(0.25)
            yield
        finally:
            if lock is not None:
                try:
                    await connection.scalar(text("SELECT pg_advisory_unlock(:key)"), {"key": lock})
                except BaseException:
                    await connection.invalidate()
                    raise
            elif connection.invalidated is False:
                # Cancellation during acquisition can leave an unknown session lock.
                await connection.invalidate()


async def run_cancellable[T](
    work: Awaitable[T],
    check: Callable[[], Awaitable[bool]],
    poll_seconds: float,
) -> T:
    async def watchdog() -> None:
        while not await check():  # noqa: ASYNC110 - check reads durable PostgreSQL state
            await asyncio.sleep(poll_seconds)

    task = asyncio.ensure_future(work)
    watcher = asyncio.create_task(watchdog())
    try:
        done, _ = await asyncio.wait({task, watcher}, return_when=asyncio.FIRST_COMPLETED)
        if watcher in done:
            watcher.result()
            raise asyncio.CancelledError
        return task.result()
    finally:
        task.cancel()
        watcher.cancel()
        await asyncio.gather(task, watcher, return_exceptions=True)


@dataclass(slots=True)
class Computation:
    result: dict[str, Any] | None = None
    usage: dict[str, Any] | None = None
    validation: dict[str, Any] | None = None
    model_version: str | None = None
    error: AIError | None = None
    embedding: PreparedEmbedding | None = None


class OperationService:
    def __init__(self, sessions: async_sessionmaker[AsyncSession], settings: Settings) -> None:
        self.sessions = sessions
        self.settings = settings

    async def submit(
        self, kind: str, data: dict[str, Any], correlation_id: str, *, owner_id: UUID | None = None
    ) -> AIOperation:
        enabled = (
            self.settings.embeddings_enabled if kind == "embedding" else self.settings.ai_enabled
        )
        if not enabled:
            raise AIError("ai_disabled", "This local AI capability is disabled")
        if self.settings.broker_url is None:
            raise AIError("ai_unavailable", "AI task broker is not configured")
        prompt = _PROMPTS.get(kind)
        async with self.sessions() as session:
            if owner_id is not None:
                await lock_active_owner(session, owner_id)
                pending = await session.scalar(
                    select(func.count())
                    .select_from(AIOperation)
                    .where(owns_operation(owner_id), AIOperation.status.in_(_ACTIVE))
                )
                if int(pending or 0) >= self.settings.max_pending_ai_per_user:
                    raise AIError("ai_queue_full", "AI operation limit reached for this account")
            await admit_ai(session, self.settings)
            operation = AIOperation(
                owner_id=owner_id,
                operation_type=kind,
                status="queued",
                request_data=data,
                correlation_id=correlation_id[:100],
                provider="sentence_transformers" if kind == "embedding" else "ollama",
                model_identifier=self.settings.embedding_model
                if kind == "embedding"
                else self.settings.ollama_model,
                model_version=self.settings.embedding_model_version
                if kind == "embedding"
                else None,
                prompt_name=prompt.name if prompt else None,
                prompt_version=prompt.version if prompt else None,
            )
            if kind == "embedding":
                query = select(ExtractedRecord).where(ExtractedRecord.id == UUID(data["record_id"]))
                if owner_id is not None:
                    query = query.where(ExtractedRecord.job_id.in_(owned_jobs(owner_id)))
                record = await session.scalar(query)
                if record is None:
                    raise ResourceNotFoundError("record was not found")
                operation.job_id = record.job_id
            session.add(operation)
            await session.flush()
            add_operation_event(session, operation)
            await session.commit()
            return operation

    async def cancel(self, operation_id: UUID) -> AIOperation:
        async with self.sessions() as session:
            operation = await session.get(AIOperation, operation_id, with_for_update=True)
            if operation is None or operation.run_id is not None:
                raise ResourceNotFoundError("standalone AI operation was not found")
            if operation.status in _ACTIVE:
                operation.cancellation_requested_at = utc_now()
                if operation.status == "queued":
                    terminal(operation, "cancelled")
                await session.commit()
            return operation

    async def claim(self, operation_id: UUID, generation: int) -> AIOperation | None:
        async with self.sessions() as session:
            operation = await session.get(AIOperation, operation_id, with_for_update=True)
            if (
                operation is None
                or operation.status != "queued"
                or operation.generation != generation
            ):
                return None
            if not await owner_enabled(session, operation.owner_id):
                terminal(operation, "cancelled")
                await session.commit()
                return None
            operation.status = "running"
            operation.generation += 1
            operation.started_at = utc_now()
            operation.lease_expires_at = utc_now() + timedelta(
                seconds=self.settings.lease_duration_seconds
            )
            await session.commit()
            return operation

    async def heartbeat(self, operation_id: UUID, token: int, *, renew: bool) -> bool:
        async with self.sessions() as session:
            operation = await session.get(AIOperation, operation_id, with_for_update=renew)
            if not self.owns(operation, token) or (
                operation and operation.cancellation_requested_at is not None
            ):
                return False
            if renew and operation is not None:
                operation.lease_expires_at = utc_now() + timedelta(
                    seconds=self.settings.lease_duration_seconds
                )
                await session.commit()
            return True

    @staticmethod
    def owns(operation: AIOperation | None, token: int) -> bool:
        return bool(
            operation is not None
            and operation.status == "running"
            and operation.generation == token
            and operation.lease_expires_at is not None
            and operation.lease_expires_at > utc_now()
        )

    async def finish(self, operation_id: UUID, token: int, outcome: Computation) -> bool:
        async with self.sessions() as session:
            operation = await session.get(AIOperation, operation_id, with_for_update=True)
            if operation is None or not self.owns(operation, token):
                return False
            if operation.cancellation_requested_at is not None:
                terminal(operation, "cancelled")
            else:
                if outcome.embedding is not None and outcome.error is None:
                    try:
                        await session.execute(text("SET LOCAL lock_timeout = '2s'"))
                        async with session.begin_nested():
                            await store_embedding(session, outcome.embedding, self.settings)
                            if self.settings.semantic_dedup_enabled:
                                record = await session.get(
                                    ExtractedRecord, outcome.embedding.record_id
                                )
                                assert record is not None
                                matches = await similar_records(
                                    session, record, outcome.embedding.fields, self.settings, 10
                                )
                                outcome.usage = {
                                    **(outcome.usage or {}),
                                    "semantic_candidates": len(matches),
                                }
                                outcome.result = {
                                    **(outcome.result or {}),
                                    "suggestions": [m.model_dump(mode="json") for m in matches],
                                }
                    except AIError as exc:
                        outcome.error = exc
                        outcome.result = None
                if not self.owns(operation, token):
                    return False
                operation.result = outcome.result
                operation.usage = outcome.usage
                operation.validation = outcome.validation
                operation.model_version = outcome.model_version or operation.model_version
                terminal(operation, "failed" if outcome.error else "succeeded", outcome.error)
            await session.commit()
            return True

    async def execute(self, operation_id: UUID, generation: int) -> None:
        operation = await self.claim(operation_id, generation)
        if operation is None:
            return
        token = operation.generation
        last_renewed = perf_counter()

        async def stopped() -> bool:
            nonlocal last_renewed
            renew = perf_counter() - last_renewed >= self.settings.heartbeat_interval_seconds
            alive = await self.heartbeat(operation_id, token, renew=renew)
            if renew:
                last_renewed = perf_counter()
            return not alive

        outcome = Computation()
        try:
            async with asyncio.timeout(self.settings.ai_timeout_seconds):
                await run_cancellable(
                    self.compute(operation, outcome),
                    stopped,
                    self.settings.cancellation_polling_interval_seconds,
                )
        except TimeoutError:
            outcome.error = AIError("ai_timeout", "Local AI operation exceeded its deadline")
        except AIError as exc:
            outcome.error = exc
        except asyncio.CancelledError:
            # Process interruption is recovered by its lease.
            with suppress(Exception):
                await self.finish(
                    operation_id,
                    token,
                    Computation(error=AIError("ai_interrupted", "AI operation was interrupted")),
                )
            task = asyncio.current_task()
            if task is not None and task.cancelling():
                raise
            return
        except Exception as exc:
            logger.warning("AI operation failed", extra={"exception_type": type(exc).__name__})
            outcome.error = AIError("ai_operation_failed", "Local AI operation failed")
        await self.finish(operation_id, token, outcome)

    async def compute(self, operation: AIOperation, outcome: Computation) -> None:
        settings = self.settings
        data = operation.request_data or {}
        if operation.operation_type == "embedding":
            if (
                operation.model_identifier != settings.embedding_model
                or operation.model_version != settings.embedding_model_version
            ):
                raise AIError("ai_configuration_changed", "Embedding model changed; submit again")
            payload = EmbeddingRequest.model_validate({"fields": data["fields"]})
            async with self.sessions() as session:
                record = await session.get(ExtractedRecord, UUID(data["record_id"]))
                if record is None:
                    raise AIError("record_unavailable", "Record was not found")
            started = perf_counter()
            async with inference_slot(self.sessions, settings):
                outcome.embedding = await prepare_embedding(
                    record, payload.fields, LocalEmbeddings(settings)
                )
            outcome.usage = {"embedding_ms": int((perf_counter() - started) * 1000)}
            outcome.model_version = settings.embedding_model_version
            outcome.result = {
                "record_id": str(record.id),
                "fields": payload.fields,
                "content_hash": record.content_hash,
            }
            return
        if operation.model_identifier != settings.ollama_model:
            raise AIError("ai_configuration_changed", "Ollama model changed; submit again")
        extract_request = (
            ExtractionRequest.model_validate(data)
            if operation.operation_type == "extract"
            else None
        )
        selector_request = (
            SelectorRequest.model_validate(data)
            if operation.operation_type == "selectors"
            else None
        )
        page_input = extract_request or selector_request
        page = (
            await self.fetch_page(str(page_input.url), page_input.render_mode.value)
            if page_input
            else None
        )
        async with httpx.AsyncClient(
            trust_env=False, timeout=httpx.Timeout(settings.ai_timeout_seconds, connect=3)
        ) as client:
            wants_model = (
                extract_request is None or extract_request.strategy != Strategy.DETERMINISTIC
            )
            provider = (
                OllamaProvider(settings, client) if wants_model and settings.ai_enabled else None
            )
            workflow = ExtractionWorkflow(settings, provider)
            try:
                if operation.operation_type == "schema":
                    if provider is None:
                        raise AIError("ai_disabled", "Local AI is disabled")
                    async with inference_slot(self.sessions, settings):
                        proposal = await SCHEMA.run(
                            provider, settings, SchemaRequest.model_validate(data).model_dump()
                        )
                    outcome.result = proposal.model_dump(mode="json")
                elif selector_request and page:
                    async with inference_slot(self.sessions, settings):
                        outcome.result = await workflow.selectors(
                            selector_request, page.html, page.final_url
                        )
                elif extract_request and page:
                    if wants_model:
                        async with inference_slot(self.sessions, settings):
                            outcome.result = await workflow.extract(
                                extract_request, page.html, page.final_url
                            )
                    else:
                        outcome.result = await workflow.extract(
                            extract_request, page.html, page.final_url
                        )
                    if any(record["required_missing"] for record in outcome.result["records"]):
                        outcome.error = AIError(
                            "ai_required_fields_missing", "Required fields lack valid evidence"
                        )
                    elif extract_request.strategy == Strategy.AI and not (
                        provider and provider.usage.completed_calls
                    ):
                        outcome.error = AIError(
                            "ai_no_inference", "AI extraction did not execute inference"
                        )
                if outcome.result is None:
                    raise AIError("ai_operation_invalid", "Unsupported AI operation")
            finally:
                outcome.validation = asdict(workflow.metrics)
                if provider is not None:
                    outcome.usage = provider.usage.model_dump()
                    if provider.model is not None:
                        outcome.model_version = provider.model.digest

    async def fetch_page(self, url: str, render_mode: str) -> ScrapeResult:
        from crawlmind.jobs.execution import production_scraper_context_factory

        config = JobExecutionConfiguration.model_validate({"render_mode": render_mode})
        request = ScrapeRequest.model_validate(
            {
                "url": url,
                "render_mode": render_mode,
                "extraction": None,
                "timeout_seconds": self.settings.default_timeout_seconds,
                "max_response_bytes": self.settings.max_response_bytes,
                "requests_per_second": self.settings.default_requests_per_second,
            }
        )
        try:
            async with production_scraper_context_factory(self.settings)(config) as scraper:
                return await scraper.scrape(request)
        except (ScrapingError, httpx.HTTPError) as exc:
            raise AIError(
                "ai_page_unavailable", "Page fetch failed or was denied by scraping policy"
            ) from exc

    async def reconcile(self) -> None:
        async with self.sessions() as session:
            expired = await session.scalars(
                select(AIOperation)
                .where(
                    AIOperation.status == "running",
                    AIOperation.run_id.is_(None),
                    AIOperation.lease_expires_at <= utc_now(),
                )
                .order_by(AIOperation.lease_expires_at)
                .limit(self.settings.outbox_batch_size)
                .with_for_update(skip_locked=True)
            )
            for operation in expired:
                if operation.cancellation_requested_at is not None:
                    terminal(operation, "cancelled")
                elif operation.generation >= self.settings.maximum_execution_attempts:
                    terminal(
                        operation,
                        "failed",
                        AIError("ai_worker_lost", "AI operation exhausted recovery attempts"),
                    )
                else:
                    operation.status = "queued"
                    operation.lease_expires_at = None
                    add_operation_event(session, operation)
            await session.commit()
