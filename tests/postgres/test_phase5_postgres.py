import asyncio
import json
import os
import sys
import threading
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import timedelta
from pathlib import Path
from uuid import UUID

import httpx
import pytest
from celery import Celery  # type: ignore[import-untyped]
from celery.contrib.testing.worker import start_worker  # type: ignore[import-untyped]
from sqlalchemy import func, select
from werkzeug.wrappers import Response

from crawlmind.config import Settings
from crawlmind.database import Database
from crawlmind.database.models import (
    RecoveryAttempt,
    RecoveryCandidate,
    RecoveryEvent,
    RunRecordObservation,
    ScrapingJob,
    ScrapingJobVersion,
    ScrapingRun,
    SelectorProfile,
    TaskOutbox,
    WorkerHeartbeat,
    utc_now,
)
from crawlmind.execution.coordinator import ExecutionCoordinator
from crawlmind.jobs.errors import ResourceConflictError
from crawlmind.jobs.execution import ManualExecutionService
from crawlmind.jobs.schemas import JobCreate, JobExecutionConfiguration, JobPatch
from crawlmind.jobs.service import JobService
from crawlmind.main import create_app
from crawlmind.messaging.outbox import OutboxDispatcher
from crawlmind.recovery.evaluation import CONFIG, SCHEMA
from crawlmind.recovery.schemas import PolicyMode, RecoveryPolicy
from crawlmind.recovery.service import RecoveryService
from crawlmind.scraping.http import HttpScraper
from crawlmind.scraping.models import RenderMode
from crawlmind.scraping.robots import HttpRobotsChecker
from crawlmind.scraping.security import UrlSafetyPolicy

pytestmark = [pytest.mark.postgres, pytest.mark.integration]
DATA = json.loads(Path("tests/fixtures/phase5/development.json").read_text(encoding="utf-8"))
SCENES = {case["name"]: case.get("html", DATA["reference"]) for case in DATA["cases"]}


@pytest.fixture
def catalog(httpserver):
    state = {"scene": "A_reference"}

    def page(request):
        html = SCENES[state["scene"]]
        if request.path == "/catalog2":
            html = html.replace("Laptop A", "Laptop C").replace("Laptop B", "Laptop D")
        else:
            html += '<a rel="next" href="/catalog2">Next</a>'
        return Response(html, content_type="text/html; charset=utf-8")

    httpserver.expect_request("/catalog").respond_with_handler(page)
    httpserver.expect_request("/catalog2").respond_with_handler(page)
    httpserver.expect_request("/robots.txt").respond_with_data("User-agent: *\nAllow: /\n")
    return httpserver.url_for("/catalog"), state


@asynccontextmanager
async def scraper_context(_config: JobExecutionConfiguration) -> AsyncIterator[HttpScraper]:
    policy = UrlSafetyPolicy.for_tests()
    async with httpx.AsyncClient(trust_env=False) as client:
        yield HttpScraper(policy, client=client, robots=HttpRobotsChecker(client, policy))


def settings_for(url: str, *, ai: bool = False) -> Settings:
    return Settings(
        database_url=url,
        broker_url=os.getenv("CRAWLMIND_TEST_BROKER_URL") or "redis://127.0.0.1:1/15",
        default_requests_per_second=100,
        ai_enabled=ai,
        ollama_base_url="http://127.0.0.1:1",
        recovery_timeout_seconds=12,
        cancellation_polling_interval_seconds=0.25,
    )


async def seed_job(
    sessions, settings, url, *, mode=PolicyMode.SUGGEST_ONLY, multipage=False, ai=False
):
    config = CONFIG.model_copy(
        update={
            "requests_per_second": 100,
            "render_mode": RenderMode.HTTP,
            "pagination": CONFIG.pagination.model_copy(update={"max_pages": 2, "crawl_depth": 1})
            if multipage
            else CONFIG.pagination,
        }
    )
    async with sessions() as session:
        job = await JobService(session, settings, UrlSafetyPolicy.for_tests()).create(
            JobCreate(
                name="Recovery catalog",
                target_url=url,
                configuration=config,
                extraction_schema=SCHEMA,
            )
        )
        job.recovery_policy = RecoveryPolicy(mode=mode, allow_ai=ai, cooldown_seconds=0).model_dump(
            mode="json"
        )
        await session.commit()
        return job.id


async def get_attempt(sessions, run_id):
    async with sessions() as session:
        row = await session.scalar(
            select(RecoveryAttempt).where(RecoveryAttempt.original_run_id == run_id)
        )
        assert row is not None
        return row


async def state(sessions, attempt_id):
    async with sessions() as session:
        row = await session.get(RecoveryAttempt, attempt_id)
        assert row is not None
        return row


async def test_manual_api_recovery_promotes_and_verifies_multi_record(
    pg_sessions, postgres_url, catalog, login_client
) -> None:
    url, fixture = catalog
    settings = settings_for(postgres_url)
    context = ManualExecutionService(pg_sessions, settings, scraper_context)
    job_id = await seed_job(pg_sessions, settings, url)
    before = await context.execute(job_id, "before")
    assert before.status == "succeeded" and before.records_extracted == 2
    fixture["scene"] = "B_classes"
    failed = await context.execute(job_id, "broken")
    assert failed.status == "failed" and failed.recovery_diagnostic["eligible"] is True
    row = await get_attempt(pg_sessions, failed.id)
    service = RecoveryService(pg_sessions, settings, scraper_context)
    await service.execute(row.id, row.generation)
    db = Database(settings)
    app = create_app(
        settings,
        database=db,
        url_policy=UrlSafetyPolicy.for_tests(),
        scraper_context_factory=scraper_context,
    )
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            await login_client(client, legacy_job=job_id)
            assert (await client.get(f"/api/v1/jobs/{job_id}/recovery-policy")).json()[
                "mode"
            ] == "suggest_only"
            repeat = await client.post(f"/api/v1/runs/{failed.id}/recover")
            assert repeat.status_code == 202 and repeat.json()["attempt_id"] == str(row.id)
            detail = await client.get(repeat.json()["status_url"])
            assert detail.json()["status"] == "awaiting_approval"
            candidates = await client.get(f"/api/v1/recovery-attempts/{row.id}/candidates")
            candidate = candidates.json()[0]
            assert candidate["plan"]["container"] == ".item"
            assert candidate["evidence_summary"]["records"] == 2
            approve = await client.post(
                f"/api/v1/recovery-attempts/{row.id}/approve",
                json={"candidate_id": candidate["id"]},
            )
            assert approve.status_code == 202 and approve.json()["status"] == "approval_queued"
            approved = await state(pg_sessions, row.id)
            await service.execute(row.id, approved.generation)
            promoted = await state(pg_sessions, row.id)
            assert promoted.status == "verifying" and promoted.verification_run_id is not None
            with pytest.raises(ResourceConflictError, match="verification"):
                await ExecutionCoordinator(pg_sessions, settings).submit(
                    job_id, correlation_id="held", idempotency_key=None
                )
            verified = await context.execute_distributed(
                promoted.verification_run_id, task_id="verify", worker_id="test"
            )
            assert verified.status == "succeeded" and verified.records_extracted == 2
            await service.finish_verification(verified.id)
            final = await client.get(repeat.json()["status_url"])
            assert final.json()["status"] == "recovered"
            metrics = await client.get("/api/v1/recovery/metrics")
            assert metrics.status_code == 200, metrics.text
            assert metrics.json()["terminal_success_rate"] == 1
            assert metrics.json()["promotions"] == 1
            assert metrics.json()["deterministic_recoveries"] == 1
            assert metrics.json()["ai_assisted_recoveries"] == 0
            assert metrics.json()["validated_candidates"] >= 1
            assert metrics.json()["mean_seconds_to_recovery"] >= 0
            events = await client.get(f"/api/v1/recovery-attempts/{row.id}/events")
            assert {event["event_type"] for event in events.json()} >= {
                "awaiting_approval",
                "verifying",
                "recovered",
            }
    finally:
        await db.dispose()
    async with pg_sessions() as session:
        versions = (
            await session.scalars(
                select(ScrapingJobVersion).order_by(ScrapingJobVersion.version_number)
            )
        ).all()
        assert [version.version_number for version in versions] == [1, 2]
        assert versions[0].configuration["record_container"] == ".product"
        assert versions[1].recovery_provenance["approval"] == "manual"
        assert await session.scalar(select(func.count()).select_from(RunRecordObservation)) == 4
        assert await session.scalar(select(func.count()).select_from(SelectorProfile)) == 2
        original = await session.get(ScrapingRun, failed.id)
        assert original is not None and original.status == "failed"


@pytest.mark.parametrize("verification_passes", [True, False])
async def test_opt_in_automatic_promotion_and_guarded_rollback(
    pg_sessions, postgres_url, catalog, verification_passes
) -> None:
    url, fixture = catalog
    settings = settings_for(postgres_url)
    context = ManualExecutionService(pg_sessions, settings, scraper_context)
    job_id = await seed_job(
        pg_sessions, settings, url, multipage=True, mode=PolicyMode.AUTO_RECOVER
    )
    assert (await context.execute(job_id, "profile")).records_extracted == 4
    fixture["scene"] = "F_dynamic"
    failed = await context.execute(job_id, "broken")
    row = await get_attempt(pg_sessions, failed.id)
    service = RecoveryService(pg_sessions, settings, scraper_context)
    await service.execute(row.id, row.generation)
    promoted = await state(pg_sessions, row.id)
    assert promoted.status == "verifying" and promoted.approval_kind == "automatic"
    if not verification_passes:
        fixture["scene"] = "E_missing"
    verification = await context.execute_distributed(
        promoted.verification_run_id, task_id="auto-verify", worker_id="test"
    )
    await service.finish_verification(verification.id)
    result = await state(pg_sessions, row.id)
    async with pg_sessions() as session:
        job = await session.get(ScrapingJob, job_id)
        assert job is not None
        if verification_passes:
            assert verification.records_extracted == 4
            assert result.status == "recovered" and job.current_version == 2
        else:
            assert verification.status == "failed" and verification.records_extracted == 0
            assert result.status == "rolled_back" and job.current_version == 3
            rolled = await session.get(ScrapingJobVersion, result.rollback_job_version_id)
            assert rolled is not None and rolled.recovery_provenance["kind"] == "rollback"
            source = await session.get(ScrapingJobVersion, row.source_job_version_id)
            assert source is not None and rolled.extraction_schema == source.extraction_schema
            assert await session.scalar(select(func.count()).select_from(RunRecordObservation)) == 4
            restored = await JobService(
                session, settings, UrlSafetyPolicy.for_tests()
            ).restore_version(job_id, 2, 3)
            assert (
                restored.version_number == 4
                and restored.recovery_provenance["kind"] == "manual_restore"
            )


async def test_stale_approval_cancellation_and_lease_expiry(
    pg_sessions, postgres_url, catalog
) -> None:
    url, fixture = catalog
    settings = settings_for(postgres_url)
    context = ManualExecutionService(pg_sessions, settings, scraper_context)
    job_id = await seed_job(pg_sessions, settings, url)
    await context.execute(job_id, "profile")
    fixture["scene"] = "B_classes"
    failed = await context.execute(job_id, "broken")
    row = await get_attempt(pg_sessions, failed.id)
    service = RecoveryService(pg_sessions, settings, scraper_context)
    claims = await asyncio.gather(
        service.claim(row.id, row.generation), service.claim(row.id, row.generation)
    )
    assert sum(claim is not None for claim in claims) == 1
    async with pg_sessions() as session:
        running = await session.get(RecoveryAttempt, row.id)
        running.lease_expires_at = utc_now() - timedelta(seconds=1)
        await session.commit()
    await service.reconcile()
    refreshed = await state(pg_sessions, row.id)
    assert refreshed.status == "queued" and refreshed.generation == row.generation + 1
    await service.fail(row.id, row.generation, "old_worker")
    assert (await state(pg_sessions, row.id)).status == "queued"
    await service.execute(row.id, refreshed.generation)
    async with pg_sessions() as session:
        candidate = await session.scalar(
            select(RecoveryCandidate).where(RecoveryCandidate.recovery_attempt_id == row.id)
        )
        assert candidate is not None
        candidate_id = candidate.id
        await JobService(session, settings, UrlSafetyPolicy.for_tests()).update(
            job_id,
            JobPatch(
                configuration=CONFIG.model_copy(update={"requests_per_second": 2}),
            ),
        )
    with pytest.raises(ResourceConflictError, match="stale"):
        await service.approve(row.id, candidate_id)
    assert (await service.act(row.id, "cancel")).status == "cancelled"
    await service.execute(row.id, refreshed.generation)
    async with pg_sessions() as session:
        job = await session.get(ScrapingJob, job_id)
        assert job is not None and job.current_version == 2
        assert await session.scalar(select(func.count()).select_from(RecoveryEvent)) >= 5


@pytest.mark.parametrize("model_stalls", [False, True], ids=["unavailable", "timeout"])
async def test_ambiguous_recovery_survives_local_ai_failure(
    pg_sessions, postgres_url, catalog, monkeypatch: pytest.MonkeyPatch, model_stalls: bool
) -> None:
    url, fixture = catalog
    settings = settings_for(postgres_url, ai=True)
    if model_stalls:
        settings = settings.model_copy(update={"recovery_timeout_seconds": 5})

        async def stalled_inference(*_args: object) -> None:
            await asyncio.sleep(30)

        monkeypatch.setattr("crawlmind.recovery.service.propose_ai", stalled_inference)
    context = ManualExecutionService(pg_sessions, settings, scraper_context)
    job_id = await seed_job(pg_sessions, settings, url, ai=True, mode=PolicyMode.AUTO_RECOVER)
    await context.execute(job_id, "profile")
    fixture["scene"] = "D_ambiguous"
    run = await context.execute(job_id, "broken")
    row = await get_attempt(pg_sessions, run.id)
    async with pg_sessions() as session:
        now = utc_now()
        session.add(
            WorkerHeartbeat(
                worker_id="test-ai-worker",
                hostname="fixture",
                queues=["ai"],
                concurrency=1,
                status="online",
                software_version="fixture-test",
                started_at=now,
                last_seen_at=now,
            )
        )
        await session.commit()
    service = RecoveryService(pg_sessions, settings, scraper_context)
    await service.execute(row.id, row.generation)
    queued = await state(pg_sessions, row.id)
    assert queued.status == "ai_queued"
    await service.execute(row.id, queued.generation)
    final = await state(pg_sessions, row.id)
    assert final.status == "awaiting_approval" and final.summary["ambiguous"] is True
    assert final.summary["ai_error"] == ("ai_timeout" if model_stalls else "ai_unavailable")
    assert final.promoted_job_version_id is None


@pytest.mark.celery
@pytest.mark.valkey
async def test_recovery_outbox_real_celery_worker(pg_sessions, postgres_url, catalog) -> None:
    broker = os.getenv("CRAWLMIND_TEST_BROKER_URL")
    if not broker:
        pytest.skip("CRAWLMIND_TEST_BROKER_URL is not configured")
    url, fixture = catalog
    settings = settings_for(postgres_url)
    context = ManualExecutionService(pg_sessions, settings, scraper_context)
    job_id = await seed_job(pg_sessions, settings, url)
    await context.execute(job_id, "profile")
    fixture["scene"] = "B_classes"
    failed = await context.execute(job_id, "broken")
    row = await get_attempt(pg_sessions, failed.id)
    celery = Celery("crawlmind-recovery-test", broker=broker)
    celery.conf.update(accept_content=["json"], task_serializer="json", task_ignore_result=True)
    deliveries = []
    duplicate_finished = threading.Event()

    @celery.task(name="crawlmind.execute_recovery")
    def consume(attempt_id: str, generation: int) -> None:
        async def execute() -> None:
            db = Database(settings)
            try:
                await RecoveryService(
                    db.require_session_factory(), settings, scraper_context
                ).execute(UUID(attempt_id), generation)
            finally:
                await db.dispose()

        asyncio.run(execute())
        deliveries.append(attempt_id)
        if len(deliveries) == 2:
            duplicate_finished.set()

    with start_worker(
        celery, pool="solo", concurrency=1, perform_ping_check=False, queues=["scraping"]
    ):
        assert await OutboxDispatcher(pg_sessions, celery, settings).dispatch_once() == 1
        async with asyncio.timeout(12):
            for _ in range(100):
                final = await state(pg_sessions, row.id)
                if final.status == "awaiting_approval":
                    break
                await asyncio.sleep(0.1)
        assert final.status == "awaiting_approval" and final.execution_count == 1
        celery.send_task(
            "crawlmind.execute_recovery", args=[str(row.id), row.generation], queue="scraping"
        )
        assert await asyncio.to_thread(duplicate_finished.wait, 5)
    assert (await state(pg_sessions, row.id)).execution_count == 1
    async with pg_sessions() as session:
        assert (
            await session.scalar(
                select(func.count())
                .select_from(TaskOutbox)
                .where(
                    TaskOutbox.recovery_attempt_id == row.id,
                    TaskOutbox.status == "published",
                )
            )
            == 1
        )


async def test_policy_default_cooldown_and_retry(
    pg_sessions, postgres_url, catalog, login_client
) -> None:
    url, fixture = catalog
    settings = settings_for(postgres_url)
    context = ManualExecutionService(pg_sessions, settings, scraper_context)
    job_id = await seed_job(pg_sessions, settings, url)
    async with pg_sessions() as session:
        job = await session.get(ScrapingJob, job_id)
        job.recovery_policy = None
        await session.commit()
    database = Database(settings)
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=create_app(settings, database=database)),
            base_url="http://testserver",
        ) as client:
            await login_client(client, legacy_job=job_id)
            path = f"/api/v1/jobs/{job_id}/recovery-policy"
            assert (await client.get(path)).json()["mode"] == "disabled"
            response = await client.patch(path, json={"cooldown_seconds": 3600})
            assert response.status_code == 200 and response.json()["mode"] == "suggest_only"
            assert (await client.patch(path, json={"minimum_samples": 1})).status_code == 422
    finally:
        await database.dispose()
    await context.execute(job_id, "profile")
    fixture["scene"] = "B_classes"
    broken = await context.execute(job_id, "broken")
    row = await get_attempt(pg_sessions, broken.id)
    service = RecoveryService(pg_sessions, settings, scraper_context)
    assert await service.claim(row.id, row.generation) is not None
    await service.fail(row.id, row.generation, "test_failure")
    retried = await service.act(row.id, "retry")
    assert retried.status == "queued" and retried.retry_count == 1
    assert (await service.act(row.id, "retry")).generation == retried.generation
    await service.execute(row.id, retried.generation)
    assert (await service.act(row.id, "reject")).status == "rejected"
    again = await context.execute(job_id, "still-broken")
    assert again.status == "failed" and again.recovery_diagnostic["eligible"] is True
    with pytest.raises(ResourceConflictError, match="cooldown"):
        await service.submit(again.id)


async def test_interrupted_process_requeues_after_actual_lease_expiry(
    pg_sessions, postgres_url, catalog
) -> None:
    url, fixture = catalog
    settings = settings_for(postgres_url).model_copy(
        update={"lease_duration_seconds": 15, "heartbeat_interval_seconds": 2}
    )
    context = ManualExecutionService(pg_sessions, settings, scraper_context)
    job_id = await seed_job(pg_sessions, settings, url)
    await context.execute(job_id, "profile")
    fixture["scene"] = "B_classes"
    failed = await context.execute(job_id, "broken")
    row = await get_attempt(pg_sessions, failed.id)
    child = """
import asyncio
import sys
from uuid import UUID
from crawlmind.config import Settings
from crawlmind.database import Database
from crawlmind.recovery.service import RecoveryService

async def main():
    settings = Settings()
    db = Database(settings)
    try:
        service = RecoveryService(db.require_session_factory(), settings)
        work = await service.claim(UUID(sys.argv[1]), int(sys.argv[2]))
        print('claimed' if work is not None else 'not claimed', flush=True)
        await asyncio.Event().wait()
    finally:
        await db.dispose()

asyncio.run(main())
"""
    proc = await asyncio.create_subprocess_exec(
        sys.executable,
        "-c",
        child,
        str(row.id),
        str(row.generation),
        stdout=asyncio.subprocess.PIPE,
        env={
            **os.environ,
            "PYTHONPATH": str(Path("apps/api/src").resolve()),
            "CRAWLMIND_DATABASE_URL": postgres_url,
            "CRAWLMIND_LEASE_DURATION_SECONDS": "15",
            "CRAWLMIND_HEARTBEAT_INTERVAL_SECONDS": "2",
        },
    )
    try:
        assert proc.stdout is not None
        assert (await asyncio.wait_for(proc.stdout.readline(), 20)).strip() == b"claimed"
    finally:
        if proc.returncode is None:
            proc.kill()
        await proc.wait()
    service = RecoveryService(pg_sessions, settings, scraper_context)
    stopped = await state(pg_sessions, row.id)
    assert stopped.status == "analyzing" and stopped.lease_expires_at is not None
    await asyncio.sleep(max(0, (stopped.lease_expires_at - utc_now()).total_seconds()) + 0.1)
    await service.reconcile()
    requeued = await state(pg_sessions, row.id)
    assert requeued.generation == row.generation + 1 and requeued.status == "queued"
    await service.execute(row.id, row.generation)
    assert (await state(pg_sessions, row.id)).status == "queued"
    await service.execute(row.id, requeued.generation)
    assert (await state(pg_sessions, row.id)).status == "awaiting_approval"
