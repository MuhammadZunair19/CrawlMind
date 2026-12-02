import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import httpx
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import func, select, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from crawlmind.config import Settings
from crawlmind.database import Database
from crawlmind.database.models import (
    ExtractedRecord,
    RunRecordObservation,
    RunStatus,
    ScrapingJob,
    ScrapingJobVersion,
    ScrapingRun,
)
from crawlmind.jobs.errors import ResourceConflictError
from crawlmind.jobs.execution import ManualExecutionService
from crawlmind.jobs.schemas import JobCreate, JobExecutionConfiguration, PaginationConfiguration
from crawlmind.jobs.service import JobService
from crawlmind.main import create_app
from crawlmind.scraping.models import (
    ExtractionField,
    ExtractionSchema,
    FieldEvidence,
    ScrapeRequest,
    ScrapeResult,
)
from crawlmind.scraping.security import UrlSafetyPolicy

pytestmark = [pytest.mark.postgres, pytest.mark.integration]


def alembic_config(url: str) -> Config:
    config = Config("alembic.ini")
    config.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
    return config


async def local_resolver(_host: str, _port: int) -> set[str]:
    return {"127.0.0.1"}


def job_payload(*, pagination: bool = False) -> JobCreate:
    return JobCreate(
        name="Products",
        target_url="http://fixture.test/products",
        configuration=JobExecutionConfiguration(
            identity_fields=["sku"],
            requests_per_second=1,
            pagination=PaginationConfiguration(
                link_selector="a.next",
                max_pages=2 if pagination else 1,
                crawl_depth=1 if pagination else 0,
            ),
        ),
        extraction_schema=ExtractionSchema(
            fields=[
                ExtractionField(name="sku", selector=".sku"),
                ExtractionField(name="price", selector=".price"),
            ]
        ),
    )


class MutableScraper:
    def __init__(self) -> None:
        self.price = "10.00"
        self.fail = False
        self.partial = False

    async def scrape(self, request: ScrapeRequest) -> ScrapeResult:
        url = str(request.url)
        if self.fail or (self.partial and url.endswith("/second")):
            raise RuntimeError("controlled fixture failure")
        html = (
            '<a class="next" href="/second">next</a>'
            if self.partial and not url.endswith("/second")
            else "<main></main>"
        )
        return ScrapeResult(
            requested_url=url,
            final_url=url,
            status_code=200,
            scraper="http",
            data={"sku": "A-1", "price": self.price},
            evidence={
                "sku": [
                    FieldEvidence(
                        selector=".sku",
                        source="css",
                        snippet='<span class="sku">A-1</span>',
                        confidence=1,
                    )
                ]
            },
            content_hash="a" * 64,
            elapsed_seconds=0.01,
            html=html,
        )


def scraper_context(scraper: MutableScraper):
    @asynccontextmanager
    async def context(_configuration: JobExecutionConfiguration) -> AsyncIterator[MutableScraper]:
        yield scraper

    return context


def settings(postgres_url: str) -> Settings:
    return Settings(
        database_url=postgres_url,
        default_requests_per_second=10,
        max_execution_seconds=10,
    )


async def create_job(
    sessions: async_sessionmaker[AsyncSession], app_settings: Settings, *, pagination: bool = False
) -> ScrapingJob:
    async with sessions() as session:
        return await JobService(
            session,
            app_settings,
            UrlSafetyPolicy.for_tests(resolver=local_resolver),
        ).create(job_payload(pagination=pagination))


def test_migration_downgrade_and_upgrade(postgres_url: str) -> None:
    config = alembic_config(postgres_url)
    command.downgrade(config, "base")
    command.upgrade(config, "head")


async def test_job_create_update_version_immutability_and_archive(
    pg_sessions: async_sessionmaker[AsyncSession], postgres_url: str
) -> None:
    app_settings = settings(postgres_url)
    job = await create_job(pg_sessions, app_settings)
    async with pg_sessions() as session:
        service = JobService(
            session, app_settings, UrlSafetyPolicy.for_tests(resolver=local_resolver)
        )
        fetched = await service.get(job.id)
        assert fetched.current_version == 1
        from crawlmind.jobs.schemas import JobPatch

        updated = await service.update(
            job.id,
            JobPatch(
                configuration=JobExecutionConfiguration(
                    identity_fields=["sku"], retry_limit=3, requests_per_second=1
                )
            ),
        )
        assert updated.current_version == 2
        assert len(await service.versions(job.id)) == 2
        version = await service.version(job.id, 1)
        with pytest.raises(DBAPIError):
            await session.execute(
                update(ScrapingJobVersion)
                .where(ScrapingJobVersion.id == version.id)
                .values(configuration_hash="0" * 64)
            )
            await session.commit()
        await session.rollback()
        await service.archive(job.id)
        assert (await service.get(job.id)).archived_at is not None


async def test_manual_execution_deduplication_changed_content_and_provenance(
    pg_sessions: async_sessionmaker[AsyncSession], postgres_url: str
) -> None:
    app_settings = settings(postgres_url)
    job = await create_job(pg_sessions, app_settings)
    scraper = MutableScraper()
    execution = ManualExecutionService(pg_sessions, app_settings, scraper_context(scraper))

    first = await execution.execute(job.id, "first")
    second = await execution.execute(job.id, "second")
    scraper.price = "9.00"
    third = await execution.execute(job.id, "third")

    assert first.status == RunStatus.SUCCEEDED.value
    assert first.records_inserted == 1
    assert second.duplicates_skipped == 1
    assert third.duplicates_skipped == 1
    async with pg_sessions() as session:
        records = list((await session.scalars(select(ExtractedRecord))).all())
        observations = list((await session.scalars(select(RunRecordObservation))).all())
        assert len(records) == 1
        assert records[0].data["price"] == "9.00"
        assert len(observations) == 3
        assert {item.observed_data["price"] for item in observations} == {"10.00", "9.00"}


async def test_failed_and_partial_runs_are_persisted(
    pg_sessions: async_sessionmaker[AsyncSession], postgres_url: str
) -> None:
    app_settings = settings(postgres_url)
    scraper = MutableScraper()
    failed_job = await create_job(pg_sessions, app_settings)
    execution = ManualExecutionService(pg_sessions, app_settings, scraper_context(scraper))
    scraper.fail = True
    failed = await execution.execute(failed_job.id, "failed")
    assert failed.status == RunStatus.FAILED.value
    assert failed.error_code

    scraper.fail = False
    scraper.partial = True
    partial_job = await create_job(pg_sessions, app_settings, pagination=True)
    partial = await execution.execute(partial_job.id, "partial")
    assert partial.status == RunStatus.PARTIALLY_SUCCEEDED.value
    assert partial.pages_processed == 1


async def test_active_run_conflict_and_transaction_rollback(
    pg_sessions: async_sessionmaker[AsyncSession], postgres_url: str
) -> None:
    app_settings = settings(postgres_url)
    job = await create_job(pg_sessions, app_settings)
    async with pg_sessions() as session:
        version = await session.scalar(
            select(ScrapingJobVersion).where(ScrapingJobVersion.job_id == job.id)
        )
        assert version is not None
        session.add(
            ScrapingRun(
                job_id=job.id,
                job_version_id=version.id,
                status="running",
                trigger_type="manual",
                correlation_id="existing",
            )
        )
        await session.commit()
    execution = ManualExecutionService(pg_sessions, app_settings, scraper_context(MutableScraper()))
    with pytest.raises(ResourceConflictError):
        await execution.execute(job.id, "conflict")

    async with pg_sessions() as session:
        session.add(
            ScrapingJob(
                name="Rolled back",
                target_url="https://example.com",
                current_version=1,
            )
        )
        await session.rollback()
        assert (
            await session.scalar(
                select(func.count())
                .select_from(ScrapingJob)
                .where(ScrapingJob.name == "Rolled back")
            )
            == 0
        )


async def test_concurrent_record_upsert_is_unique(
    pg_sessions: async_sessionmaker[AsyncSession], postgres_url: str
) -> None:
    from crawlmind.records.service import upsert_record

    app_settings = settings(postgres_url)
    job = await create_job(pg_sessions, app_settings)
    async with pg_sessions() as session:
        version = await session.scalar(
            select(ScrapingJobVersion).where(ScrapingJobVersion.job_id == job.id)
        )
        assert version is not None
        runs = [
            ScrapingRun(
                job_id=job.id,
                job_version_id=version.id,
                status="succeeded",
                trigger_type="manual",
                correlation_id=str(index),
            )
            for index in range(2)
        ]
        session.add_all(runs)
        await session.commit()

    async def write(run: ScrapingRun) -> tuple[Any, bool]:
        async with pg_sessions() as session:
            result = await upsert_record(
                session,
                job_id=job.id,
                run_id=run.id,
                source_url="https://example.com/a",
                canonical_source_url="https://example.com/a",
                data={"sku": "A-1", "price": "10"},
                evidence={},
                schema_version=1,
                identity_fields=["sku"],
            )
            await session.commit()
            return result

    results = await asyncio.gather(*(write(run) for run in runs))
    assert sum(1 for _, inserted in results if inserted) == 1
    async with pg_sessions() as session:
        assert await session.scalar(select(func.count()).select_from(ExtractedRecord)) == 1


async def test_rest_api_pagination_execution_records_and_exports(
    pg_sessions: async_sessionmaker[AsyncSession], postgres_url: str, login_client
) -> None:
    app_settings = settings(postgres_url)
    database = Database(app_settings)
    scraper = MutableScraper()
    app = create_app(
        app_settings,
        database=database,
        url_policy=UrlSafetyPolicy.for_tests(resolver=local_resolver),
        scraper_context_factory=scraper_context(scraper),
    )
    payload = job_payload().model_dump(mode="json")
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        await login_client(client)
        created = await client.post("/api/v1/jobs", json=payload)
        assert created.status_code == 201, created.text
        job_id = created.json()["id"]
        fetched = await client.get(f"/api/v1/jobs/{job_id}")
        assert fetched.status_code == 200
        page = await client.get("/api/v1/jobs", params={"page_size": 1, "sort": "name"})
        assert page.json()["total"] == 1
        run = await client.post(f"/api/v1/jobs/{job_id}/run")
        assert run.status_code == 200, run.text
        run_id = run.json()["id"]
        records = await client.get(f"/api/v1/runs/{run_id}/records")
        assert records.json()["total"] == 1
        csv_response = await client.get(
            "/api/v1/records/export", params={"format": "csv", "job_id": job_id}
        )
        assert csv_response.status_code == 200
        assert csv_response.headers["content-type"].startswith("text/csv")
        json_response = await client.get(
            "/api/v1/records/export", params={"format": "json", "job_id": job_id}
        )
        assert json_response.json()["metadata"]["count"] == 1
        readiness = await client.get("/api/v1/health/ready")
        assert readiness.status_code == 200
    await database.dispose()
