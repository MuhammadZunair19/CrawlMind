import asyncio
import math
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import timedelta
from uuid import UUID

import httpx
import pytest
from celery import Celery  # type: ignore[import-untyped]
from celery.contrib.testing.worker import start_worker  # type: ignore[import-untyped]
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from crawlmind.ai.embeddings import PreparedEmbedding, similar_records, store_embedding
from crawlmind.ai.operations import Computation, OperationService, inference_slot
from crawlmind.ai.provider import AIError
from crawlmind.config import Settings
from crawlmind.database import Database
from crawlmind.database.models import (
    AIOperation,
    ExtractedRecord,
    RecordEmbedding,
    ScrapingJob,
    ScrapingJobVersion,
    ScrapingRun,
    TaskOutbox,
    utc_now,
)
from crawlmind.execution.coordinator import ExecutionCoordinator
from crawlmind.jobs.execution import ManualExecutionService
from crawlmind.jobs.schemas import JobExecutionConfiguration
from crawlmind.main import create_app
from crawlmind.messaging.outbox import OutboxDispatcher
from crawlmind.scraping.models import ScrapeRequest, ScrapeResult

pytestmark = [pytest.mark.postgres, pytest.mark.integration]


def settings_for(url: str) -> Settings:
    return Settings(
        database_url=url,
        broker_url=os.getenv("CRAWLMIND_TEST_BROKER_URL") or "redis://127.0.0.1:1/15",
        ai_enabled=True,
        ollama_base_url="http://127.0.0.1:1",
        ai_timeout_seconds=5,
        cancellation_polling_interval_seconds=0.25,
    )


async def seed_job(
    sessions: async_sessionmaker[AsyncSession],
    strategy: str = "deterministic",
    fallback: bool = False,
) -> tuple[UUID, UUID]:
    async with sessions() as session:
        job = ScrapingJob(name="catalog", target_url="https://example.com/", current_version=1)
        session.add(job)
        await session.flush()
        version = ScrapingJobVersion(
            job_id=job.id,
            version_number=1,
            configuration={
                "target_url": job.target_url,
                "extraction_strategy": strategy,
                "ai_fields": ["rating"] if strategy == "hybrid" else [],
                "ai_allow_fallback": fallback,
            },
            extraction_schema={
                "fields": [
                    {"name": "title", "selector": ".title"},
                    {"name": "rating", "selector": ".rating", "required": False},
                ]
            },
            configuration_hash="0" * 64,
        )
        session.add(version)
        await session.commit()
        return job.id, version.id


async def test_ai_operation_outbox_cancel_recovery_and_fence(pg_sessions, postgres_url) -> None:
    settings = settings_for(postgres_url)
    service = OperationService(pg_sessions, settings)
    item = await service.submit("schema", {"instruction": "Book titles"}, "phase4-test")
    assert item.prompt_version == "1" and item.status == "queued"
    async with pg_sessions() as session:
        event = await session.scalar(
            select(TaskOutbox).where(TaskOutbox.ai_operation_id == item.id)
        )
        assert event is not None and event.payload == {
            "operation_id": str(item.id),
            "generation": 0,
        }
    claim = await service.claim(item.id, 0)
    assert claim is not None and claim.generation == 1
    assert await service.claim(item.id, 0) is None
    async with pg_sessions() as session:
        active = await session.get(AIOperation, item.id)
        assert active is not None
        active.lease_expires_at = utc_now() - timedelta(seconds=1)
        await session.commit()
    assert not await service.finish(item.id, 1, Computation(result={"fields": []}))
    await service.reconcile()
    assert await service.claim(item.id, 0) is None
    second = await service.claim(item.id, 1)
    assert second is not None and second.generation == 2
    assert not await service.finish(item.id, 1, Computation(result={"stale": True}))
    await service.cancel(item.id)
    assert await service.finish(item.id, 2, Computation(result={"cancelled_result": True}))
    async with pg_sessions() as session:
        saved = await session.get(AIOperation, item.id)
        assert saved is not None and saved.status == "cancelled"
        assert saved.result is None and saved.request_data is None
        assert await session.scalar(select(func.count()).select_from(TaskOutbox)) == 2


async def test_global_slots_and_backlog(pg_sessions, postgres_url) -> None:
    settings = settings_for(postgres_url).model_copy(update={"ai_max_pending": 1})
    service = OperationService(pg_sessions, settings)
    item = await service.submit("schema", {"instruction": "Book titles"}, "slot")
    with pytest.raises(AIError, match="backlog"):
        await service.submit("schema", {"instruction": "Book price"}, "slot")
    assert (await service.cancel(item.id)).status == "cancelled"
    entered = asyncio.Event()

    async def second() -> None:
        async with inference_slot(pg_sessions, settings):
            entered.set()

    async with inference_slot(pg_sessions, settings):
        task = asyncio.create_task(second())
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(entered.wait(), 0.1)
    await asyncio.wait_for(task, 2)
    assert entered.is_set()


async def test_pgvector_cosine_and_concurrent_upserts(pg_sessions, postgres_url) -> None:
    settings = Settings(
        embeddings_enabled=True,
        embedding_model_directory="fixture",
        embedding_model_version="fixture-1",
        embedding_dimensions=3,
        semantic_dedup_enabled=True,
    )
    job, version = await seed_job(pg_sessions)
    async with pg_sessions() as session:
        assert await session.scalar(
            text("SELECT extversion FROM pg_extension WHERE extname='vector'")
        )
        run = ScrapingRun(
            job_id=job,
            job_version_id=version,
            status="pending",
            trigger_type="manual",
            correlation_id="vector",
        )
        session.add(run)
        await session.flush()
        texts = (
            "Apple iPhone 15 128GB Black",
            "iPhone 15 by Apple, Black, 128 GB",
            "Apple iPhone 15 256GB Black",
        )
        records = [
            ExtractedRecord(
                job_id=job,
                first_seen_run_id=run.id,
                last_seen_run_id=run.id,
                source_url="https://example.com/",
                canonical_source_url="https://example.com/",
                record_key=f"{i:064d}",
                content_hash=f"{i:064d}",
                data={"title": title},
                extraction_evidence={},
                schema_version=1,
            )
            for i, title in enumerate(texts)
        ]
        session.add_all(records)
        await session.commit()

    async def save(index: int, vector: list[float]) -> None:
        record = records[index]
        async with pg_sessions() as session:
            await store_embedding(
                session,
                PreparedEmbedding(record.id, record.content_hash, ["title"], vector),
                settings,
            )
            await session.commit()

    await asyncio.gather(
        save(0, [1, 0, 0]), save(0, [1, 0, 0]), save(1, [1, 0.1, 0]), save(2, [0, 1, 0])
    )
    async with pg_sessions() as session:
        assert await session.scalar(select(func.count()).select_from(RecordEmbedding)) == 3
        assert await session.scalar(select(func.count()).select_from(ExtractedRecord)) == 3
        candidates = await similar_records(session, records[0], ["title"], settings, 10)
        assert [row.record_id for row in candidates] == [records[1].id]
        assert candidates[0].similarity == pytest.approx(0.995037, abs=1e-6)
        changed = await session.get(ExtractedRecord, records[1].id)
        assert changed is not None
        changed.content_hash = "f" * 64
        await session.commit()
        assert await similar_records(session, records[0], ["title"], settings, 10) == []


@pytest.mark.embeddings
@pytest.mark.skipif(
    os.getenv("CRAWLMIND_TEST_REAL_EMBEDDINGS") != "1",
    reason="set CRAWLMIND_TEST_REAL_EMBEDDINGS=1 with a configured local snapshot",
)
async def test_real_embeddings_persist_and_match_pgvector_search(
    pg_sessions, postgres_url, login_client
) -> None:
    settings = Settings(
        database_url=postgres_url,
        broker_url=os.getenv("CRAWLMIND_TEST_BROKER_URL") or "redis://127.0.0.1:1/15",
        ai_enabled=False,
        embeddings_enabled=True,
        semantic_dedup_enabled=True,
    )
    job, version = await seed_job(pg_sessions)
    titles = {
        "reference": "Apple iPhone 15 128GB Black",
        "duplicate": "iPhone 15 by Apple, Black, 128 GB",
        "different_storage": "Apple iPhone 15 256GB Black",
    }
    async with pg_sessions() as session:
        run = ScrapingRun(
            job_id=job,
            job_version_id=version,
            status="pending",
            trigger_type="manual",
            correlation_id="real-embeddings",
        )
        session.add(run)
        await session.flush()
        records = {
            label: ExtractedRecord(
                job_id=job,
                first_seen_run_id=run.id,
                last_seen_run_id=run.id,
                source_url="https://example.com/",
                canonical_source_url="https://example.com/",
                record_key=f"{index:064d}",
                content_hash=f"{index:064d}",
                data={"title": title},
                extraction_evidence={},
                schema_version=1,
            )
            for index, (label, title) in enumerate(titles.items())
        }
        session.add_all(records.values())
        await session.commit()

    database = Database(settings)
    try:
        app = create_app(settings, database=database)
        service = OperationService(pg_sessions, settings)
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            await login_client(client, legacy_job=job)
            for record in records.values():
                response = await client.post(
                    f"/api/v1/records/{record.id}/embedding", json={"fields": ["title"]}
                )
                assert response.status_code == 202, response.text
                payload = response.json()
                await service.execute(UUID(payload["operation_id"]), 0)
                operation = (await client.get(payload["status_url"])).json()
                assert operation["status"] == "succeeded", operation["error_code"]
                assert operation["model_version"] == settings.embedding_model_version

            async with pg_sessions() as session:
                vectors = {
                    row.record_id: row.embedding
                    for row in await session.scalars(select(RecordEmbedding))
                }
                assert await session.scalar(select(func.count()).select_from(ExtractedRecord)) == 3
            assert len(vectors) == 3
            for vector in vectors.values():
                assert len(vector) == settings.embedding_dimensions == 384
                assert math.hypot(*vector) == pytest.approx(1)

            reference = records["reference"].id
            scores = {
                label: math.fsum(
                    float(a) * float(b)
                    for a, b in zip(vectors[reference], vectors[record.id], strict=True)
                )
                for label, record in records.items()
                if record.id != reference
            }
            async with pg_sessions() as session:
                cosine = 1 - RecordEmbedding.embedding.cosine_distance(vectors[reference])
                stored_scores = {
                    record_id: float(score)
                    for record_id, score in await session.execute(
                        select(RecordEmbedding.record_id, cosine).where(
                            RecordEmbedding.record_id != reference
                        )
                    )
                }
            assert stored_scores == pytest.approx(
                {records[label].id: score for label, score in scores.items()}, abs=1e-6
            )
            response = await client.get(
                f"/api/v1/records/{reference}/similar", params={"fields": "title"}
            )
            assert response.status_code == 200, response.text
            actual = {row["record_id"]: row["similarity"] for row in response.json()}
            expected = {
                str(records[label].id): score
                for label, score in scores.items()
                if score >= settings.semantic_similarity_threshold
            }
            assert actual == pytest.approx(expected, abs=1e-6)
            print(
                f"Canonical title cosine scores at {settings.semantic_similarity_threshold:.2f}: "
                f"duplicate={scores['duplicate']:.6f}, "
                f"different_storage={scores['different_storage']:.6f}"
            )
    finally:
        await database.dispose()


class FixtureScraper:
    async def scrape(self, request: ScrapeRequest) -> ScrapeResult:
        return ScrapeResult(
            requested_url=str(request.url),
            final_url=str(request.url),
            status_code=200,
            scraper="fixture",
            html='<h2 class="title">Local Handbook</h2>',
            data={"title": "Local Handbook"} if request.extraction else {},
            evidence={},
            content_hash="0" * 64,
            elapsed_seconds=0,
        )


@asynccontextmanager
async def fixture_context(
    _configuration: JobExecutionConfiguration,
) -> AsyncIterator[FixtureScraper]:
    yield FixtureScraper()


async def test_ollama_outage_ordinary_and_hybrid_runs(pg_sessions, postgres_url) -> None:
    settings = settings_for(postgres_url)
    service = ManualExecutionService(pg_sessions, settings, fixture_context)
    regular, _ = await seed_job(pg_sessions)
    hybrid, _ = await seed_job(pg_sessions, "hybrid", True)
    ai_only, _ = await seed_job(pg_sessions, "ai")
    assert (await service.execute(regular, "ordinary")).status == "succeeded"
    coordinator = ExecutionCoordinator(pg_sessions, settings)
    for job, expected in ((hybrid, "succeeded"), (ai_only, "failed")):
        run, _ = await coordinator.submit(job, correlation_id="outage", idempotency_key=None)
        final = await service.execute_distributed(run.id, task_id=str(run.id), worker_id="ai-test")
        assert final.status == expected
        async with pg_sessions() as session:
            audit = await session.scalar(select(AIOperation).where(AIOperation.run_id == run.id))
            assert audit is not None and audit.status == expected
            if expected == "succeeded":
                assert audit.result == {"model_calls": 1, "fallback_pages": 1}
            else:
                assert audit.error_code == "ai_unavailable" and final.records_inserted == 0


@pytest.mark.celery
@pytest.mark.valkey
async def test_api_outbox_real_worker_processes_ai_operation(
    pg_sessions, postgres_url, login_client
) -> None:
    broker = os.getenv("CRAWLMIND_TEST_BROKER_URL")
    if not broker:
        pytest.skip("CRAWLMIND_TEST_BROKER_URL is not configured")
    settings = settings_for(postgres_url)
    database = Database(settings)
    celery = Celery("crawlmind-ai-test", broker=broker)
    celery.conf.update(accept_content=["json"], task_serializer="json", task_ignore_result=True)

    @celery.task(name="crawlmind.execute_ai")
    def consume(operation_id: str, generation: int) -> None:
        async def execute() -> None:
            worker_db = Database(settings)
            try:
                service = OperationService(worker_db.require_session_factory(), settings)
                await service.execute(UUID(operation_id), generation)
            finally:
                await worker_db.dispose()

        asyncio.run(execute())

    try:
        app = create_app(settings, database=database)
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            await login_client(client)
            response = await client.post(
                "/api/v1/ai/schema/generate", json={"instruction": "Extract book titles"}
            )
            assert response.status_code == 202
            status_url = response.json()["status_url"]
            with start_worker(
                celery, pool="solo", concurrency=1, perform_ping_check=False, queues=["ai"]
            ):
                assert await OutboxDispatcher(pg_sessions, celery, settings).dispatch_once() == 1
                async with asyncio.timeout(8):
                    for _ in range(80):
                        found = (await client.get(status_url)).json()
                        if found["status"] == "failed":
                            break
                        await asyncio.sleep(0.1)
                assert found["error_code"] == "ai_unavailable"
                assert found["prompt_version"] == "1"
            metrics = (await client.get("/api/v1/ai/metrics")).json()
            assert metrics["statuses"]["failed"] == 1
    finally:
        await database.dispose()
