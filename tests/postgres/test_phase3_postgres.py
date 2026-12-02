import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import timedelta
from typing import Any, cast

import httpx
import pytest
from celery import Celery  # type: ignore[import-untyped]
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from crawlmind.config import Settings
from crawlmind.database import Database
from crawlmind.database.models import (
    DeadLetterTask,
    ExecutionAttempt,
    RunStatus,
    ScheduleOccurrence,
    ScrapingRun,
    TaskOutbox,
    utc_now,
)
from crawlmind.execution.coordinator import ExecutionCoordinator
from crawlmind.execution.dead_letters import DeadLetterService
from crawlmind.execution.recovery import reconcile_expired_leases
from crawlmind.jobs.errors import ResourceConflictError
from crawlmind.jobs.execution import ManualExecutionService
from crawlmind.jobs.schemas import JobCreate, JobExecutionConfiguration
from crawlmind.jobs.service import JobService
from crawlmind.main import create_app
from crawlmind.messaging.outbox import OutboxDispatcher
from crawlmind.scheduling.schemas import ScheduleCreate
from crawlmind.scheduling.service import ScheduleDispatcher, ScheduleService
from crawlmind.scraping.models import (
    ExtractionField,
    ExtractionSchema,
    ScrapeRequest,
    ScrapeResult,
)
from crawlmind.scraping.security import UrlSafetyPolicy

pytestmark = [pytest.mark.postgres, pytest.mark.integration]


async def local_resolver(_host: str, _port: int) -> set[str]:
    return {"127.0.0.1"}


def app_settings(postgres_url: str) -> Settings:
    return Settings(
        database_url=postgres_url,
        maximum_execution_attempts=3,
        lease_duration_seconds=20,
        heartbeat_interval_seconds=2,
        retry_base_delay_seconds=1,
        retry_max_delay_seconds=2,
        max_execution_seconds=10,
    )


async def create_job(sessions: async_sessionmaker[AsyncSession], settings: Settings) -> Any:
    payload = JobCreate(
        name="Distributed products",
        target_url="http://fixture.test/products",
        configuration=JobExecutionConfiguration(identity_fields=["sku"]),
        extraction_schema=ExtractionSchema(fields=[ExtractionField(name="sku", selector=".sku")]),
    )
    async with sessions() as session:
        return await JobService(
            session, settings, UrlSafetyPolicy.for_tests(resolver=local_resolver)
        ).create(payload)


class FailingScraper:
    async def scrape(self, _request: ScrapeRequest) -> ScrapeResult:
        raise ValueError("controlled permanent configuration failure")


def failing_context():
    @asynccontextmanager
    async def context(
        _configuration: JobExecutionConfiguration,
    ) -> AsyncIterator[FailingScraper]:
        yield FailingScraper()

    return context


async def test_atomic_outbox_idempotency_duplicate_claim_and_fencing(
    pg_sessions: async_sessionmaker[AsyncSession], postgres_url: str
) -> None:
    settings = app_settings(postgres_url)
    job = await create_job(pg_sessions, settings)
    coordinator = ExecutionCoordinator(pg_sessions, settings)
    run, created = await coordinator.submit(
        job.id, correlation_id="first", idempotency_key="same-request"
    )
    duplicate, duplicate_created = await coordinator.submit(
        job.id, correlation_id="second", idempotency_key="same-request"
    )
    assert created is True
    assert duplicate_created is False
    assert duplicate.id == run.id
    async with pg_sessions() as session:
        assert await session.scalar(select(func.count()).select_from(TaskOutbox)) == 1

    first, second = await asyncio.gather(
        coordinator.claim(run.id, task_id="delivery-a", worker_id="worker-a"),
        coordinator.claim(run.id, task_id="delivery-b", worker_id="worker-b"),
    )
    owners = [owner for owner in (first, second) if owner is not None]
    assert len(owners) == 1
    stale_owner = owners[0]
    async with pg_sessions() as session:
        attempt = await session.get(ExecutionAttempt, stale_owner.attempt_id)
        assert attempt is not None
        attempt.lease_expires_at = utc_now() - timedelta(seconds=1)
        await session.commit()
    assert await reconcile_expired_leases(pg_sessions, settings) == 1
    new_owner = await coordinator.claim(run.id, task_id="delivery-c", worker_id="worker-c")
    assert new_owner is not None
    assert new_owner.fencing_token > stale_owner.fencing_token
    async with pg_sessions() as session:
        with pytest.raises(ResourceConflictError):
            await coordinator.assert_ownership(session, stale_owner)


async def test_outbox_publication_and_queued_cancellation(
    pg_sessions: async_sessionmaker[AsyncSession], postgres_url: str
) -> None:
    settings = app_settings(postgres_url)
    job = await create_job(pg_sessions, settings)
    coordinator = ExecutionCoordinator(pg_sessions, settings)
    run, _ = await coordinator.submit(job.id, correlation_id="queue", idempotency_key=None)
    published: list[str] = []

    def publish(event: TaskOutbox) -> None:
        published.append(str(event.id))

    dispatcher = OutboxDispatcher(pg_sessions, cast(Celery, object()), settings, publish=publish)
    assert await dispatcher.dispatch_once() == 1
    assert len(published) == 1
    queued = await coordinator.request_cancellation(run.id)
    assert queued.status == RunStatus.CANCELLED.value
    assert queued.cancellation_requested_at is not None


async def test_schedule_duplicate_prevention_overlap_and_misfire(
    pg_sessions: async_sessionmaker[AsyncSession], postgres_url: str
) -> None:
    settings = app_settings(postgres_url)
    job = await create_job(pg_sessions, settings)
    async with pg_sessions() as session:
        schedule = await ScheduleService(session, settings).create(
            ScheduleCreate(
                job_id=job.id,
                name="Every minute",
                cron_expression="* * * * *",
                timezone="UTC",
                misfire_policy="coalesce",
            )
        )
        schedule.next_run_at = utc_now() - timedelta(minutes=10)
        await session.commit()
    results = await asyncio.gather(
        ScheduleDispatcher(pg_sessions, settings).dispatch_due(),
        ScheduleDispatcher(pg_sessions, settings).dispatch_due(),
    )
    assert sum(results) == 1
    async with pg_sessions() as session:
        assert await session.scalar(select(func.count()).select_from(ScheduleOccurrence)) == 1
        occurrence = await session.scalar(select(ScheduleOccurrence))
        assert occurrence is not None and occurrence.status == "coalesced"

        # A second schedule on the same job is due while the first run remains active.
        overlap = await ScheduleService(session, settings).create(
            ScheduleCreate(
                job_id=job.id,
                name="Overlap",
                cron_expression="*/2 * * * *",
                timezone="UTC",
            )
        )
        overlap.next_run_at = utc_now()
        await session.commit()
    assert await ScheduleDispatcher(pg_sessions, settings).dispatch_due() == 0
    async with pg_sessions() as session:
        skipped = await session.scalar(
            select(ScheduleOccurrence).where(ScheduleOccurrence.schedule_id == overlap.id)
        )
        assert skipped is not None and skipped.status == "skipped"


async def test_failure_dead_letter_and_single_replay(
    pg_sessions: async_sessionmaker[AsyncSession], postgres_url: str
) -> None:
    settings = app_settings(postgres_url)
    job = await create_job(pg_sessions, settings)
    coordinator = ExecutionCoordinator(pg_sessions, settings)
    run, _ = await coordinator.submit(job.id, correlation_id="failure", idempotency_key=None)
    result = await ManualExecutionService(
        pg_sessions, settings, failing_context()
    ).execute_distributed(run.id, task_id="failing-delivery", worker_id="worker-a")
    assert result.status == RunStatus.FAILED.value
    async with pg_sessions() as session:
        dead_letter = await session.scalar(select(DeadLetterTask))
        assert dead_letter is not None
        service = DeadLetterService(
            session,
            settings,
            UrlSafetyPolicy.for_tests(resolver=local_resolver),
        )
        replay = await service.replay(dead_letter.id)
        assert replay.job_version_id == run.job_version_id
        with pytest.raises(ResourceConflictError):
            await service.replay(dead_letter.id)


async def test_concurrent_submission_keeps_one_active_run(
    pg_sessions: async_sessionmaker[AsyncSession], postgres_url: str
) -> None:
    settings = app_settings(postgres_url)
    job = await create_job(pg_sessions, settings)
    coordinator = ExecutionCoordinator(pg_sessions, settings)

    async def submit(key: str) -> str:
        try:
            run, _ = await coordinator.submit(job.id, correlation_id=key, idempotency_key=key)
            return str(run.id)
        except ResourceConflictError:
            return "conflict"

    outcomes = await asyncio.gather(submit("one"), submit("two"))
    assert outcomes.count("conflict") == 1
    async with pg_sessions() as session:
        assert await session.scalar(select(func.count()).select_from(ScrapingRun)) == 1


async def test_enqueue_api_is_accepted_idempotent_and_cancellable(
    pg_sessions: async_sessionmaker[AsyncSession], postgres_url: str, login_client
) -> None:
    settings = app_settings(postgres_url)
    database = Database(settings)
    app = create_app(
        settings,
        database=database,
        url_policy=UrlSafetyPolicy.for_tests(resolver=local_resolver),
        scraper_context_factory=failing_context(),
    )
    payload = JobCreate(
        name="API enqueue",
        target_url="http://fixture.test/api",
        configuration=JobExecutionConfiguration(identity_fields=["sku"]),
        extraction_schema=ExtractionSchema(fields=[ExtractionField(name="sku", selector=".sku")]),
    ).model_dump(mode="json")
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        await login_client(client)
        created = await client.post("/api/v1/jobs", json=payload)
        assert created.status_code == 201
        job_id = created.json()["id"]
        headers = {"Idempotency-Key": "api-request"}
        first = await client.post(f"/api/v1/jobs/{job_id}/enqueue", headers=headers)
        second = await client.post(f"/api/v1/jobs/{job_id}/enqueue", headers=headers)
        assert first.status_code == 202
        assert second.status_code == 202
        assert first.json()["run_id"] == second.json()["run_id"]
        cancelled = await client.post(f"/api/v1/runs/{first.json()['run_id']}/cancel")
        assert cancelled.status_code == 200
        assert cancelled.json()["status"] == "cancelled"
    await database.dispose()
