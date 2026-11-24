"""Bounded request-scoped manual execution reusable by future workers."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from datetime import datetime, timedelta
from typing import Any, Protocol, cast
from uuid import UUID

import httpx
from sqlalchemy import select, update
from sqlalchemy.engine import CursorResult
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from crawlmind.config import Settings
from crawlmind.database.models import (
    RunStatus,
    ScrapingJob,
    ScrapingJobVersion,
    ScrapingRun,
    utc_now,
)
from crawlmind.jobs.errors import ResourceConflictError, ResourceNotFoundError
from crawlmind.jobs.schemas import JobExecutionConfiguration
from crawlmind.jobs.status import validate_transition
from crawlmind.records.normalization import normalize_record
from crawlmind.records.service import upsert_record
from crawlmind.scraping.auto import AutomaticScraper
from crawlmind.scraping.base import Scraper
from crawlmind.scraping.browser import BrowserScraper
from crawlmind.scraping.crawler import Crawler
from crawlmind.scraping.http import HttpScraper
from crawlmind.scraping.models import CrawlRequest, ExtractionSchema, ScrapeRequest
from crawlmind.scraping.robots import HttpRobotsChecker
from crawlmind.scraping.security import UrlSafetyPolicy, normalize_url


class ScraperContextFactory(Protocol):
    def __call__(
        self, configuration: JobExecutionConfiguration
    ) -> AbstractAsyncContextManager[Scraper]: ...


def production_scraper_context_factory(
    settings: Settings,
) -> ScraperContextFactory:
    @asynccontextmanager
    async def context(
        configuration: JobExecutionConfiguration,
    ) -> AsyncIterator[Scraper]:
        configured_hosts = frozenset(configuration.destination_allowlist)
        policy = UrlSafetyPolicy(allowed_hosts=configured_hosts or settings.allowed_hosts)
        client = httpx.AsyncClient(follow_redirects=False, trust_env=False)
        robots = HttpRobotsChecker(client, policy)
        http = HttpScraper(
            policy,
            client=client,
            robots=robots,
            user_agent=settings.http_user_agent,
        )
        browser = BrowserScraper(
            policy,
            robots=robots,
            user_agent=settings.http_user_agent,
        )
        try:
            yield AutomaticScraper(http, browser)
        finally:
            await client.aclose()

    return context


class ManualExecutionService:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        settings: Settings,
        scraper_context_factory: ScraperContextFactory,
    ) -> None:
        self._sessions = session_factory
        self._settings = settings
        self._scrapers = scraper_context_factory
        self._semaphore = asyncio.Semaphore(settings.max_manual_executions)

    async def _load_job_version(
        self, session: AsyncSession, job_id: UUID
    ) -> tuple[ScrapingJob, ScrapingJobVersion]:
        job = await session.get(ScrapingJob, job_id)
        if job is None:
            raise ResourceNotFoundError("scraping job was not found")
        if job.archived_at is not None or not job.enabled:
            raise ResourceConflictError("scraping job is disabled or archived")
        version = await session.scalar(
            select(ScrapingJobVersion).where(
                ScrapingJobVersion.job_id == job.id,
                ScrapingJobVersion.version_number == job.current_version,
            )
        )
        if version is None:
            raise ResourceConflictError("scraping job current version is missing")
        return job, version

    async def _create_run(self, job_id: UUID, request_id: str) -> tuple[UUID, ScrapingJobVersion]:
        async with self._sessions() as session:
            job, version = await self._load_job_version(session, job_id)
            run = ScrapingRun(
                job_id=job.id,
                job_version_id=version.id,
                status=RunStatus.PENDING.value,
                trigger_type="manual",
                correlation_id=request_id[:100],
            )
            session.add(run)
            try:
                await session.commit()
            except IntegrityError as exc:
                await session.rollback()
                raise ResourceConflictError("this job already has an active execution") from exc
            return run.id, version

    async def _transition(
        self,
        run_id: UUID,
        target: RunStatus,
        **values: object,
    ) -> ScrapingRun:
        async with self._sessions() as session:
            run = await session.scalar(
                select(ScrapingRun).where(ScrapingRun.id == run_id).with_for_update()
            )
            if run is None:
                raise ResourceNotFoundError("scraping run was not found")
            validate_transition(run.status, target)
            run.status = target.value
            run.updated_at = utc_now()
            for name, value in values.items():
                setattr(run, name, value)
            await session.commit()
            await session.refresh(run)
            return run

    async def _mark_failed(
        self, run_id: UUID, exc: BaseException, started_at: datetime
    ) -> ScrapingRun:
        finished = utc_now()
        duration = max(0, int((finished - started_at).total_seconds() * 1000))
        message = (
            "manual execution exceeded its time limit"
            if isinstance(exc, TimeoutError)
            else f"manual execution failed with {type(exc).__name__}"
        )
        return await self._transition(
            run_id,
            RunStatus.FAILED,
            finished_at=finished,
            duration_ms=duration,
            error_code=type(exc).__name__[:100],
            error_message=message[:2000],
        )

    async def execute(self, job_id: UUID, request_id: str) -> ScrapingRun:
        run_id, version = await self._create_run(job_id, request_id)
        started = utc_now()
        try:
            async with asyncio.timeout(self._settings.max_execution_seconds):
                async with self._semaphore:
                    await self._transition(
                        run_id,
                        RunStatus.RUNNING,
                        started_at=started,
                        error_code=None,
                        error_message=None,
                    )
                    config_data = dict(version.configuration)
                    target_url = str(config_data.pop("target_url"))
                    configuration = JobExecutionConfiguration.model_validate(config_data)
                    extraction = ExtractionSchema.model_validate(version.extraction_schema)
                    scrape_request = ScrapeRequest(
                        url=target_url,
                        extraction=extraction,
                        render_mode=configuration.render_mode,
                        timeout_seconds=min(
                            configuration.request_timeout_seconds,
                            self._settings.default_timeout_seconds,
                        ),
                        max_response_bytes=self._settings.max_response_bytes,
                        max_retries=configuration.retry_limit,
                        requests_per_second=min(
                            configuration.requests_per_second,
                            self._settings.default_requests_per_second,
                        ),
                        respect_robots_txt=True,
                    )
                    crawl_request = CrawlRequest(
                        scrape=scrape_request,
                        max_depth=configuration.pagination.crawl_depth,
                        max_pages=configuration.pagination.max_pages,
                        concurrency=configuration.concurrency_limit,
                        link_selector=configuration.pagination.link_selector,
                        same_domain=configuration.pagination.same_domain,
                    )
                    async with self._scrapers(configuration) as scraper:
                        crawl_result = await Crawler(scraper).crawl(crawl_request)
                    if not crawl_result.pages:
                        raise RuntimeError(
                            f"all {max(1, len(crawl_result.errors))} page request(s) failed"
                        )

                    inserted_count = 0
                    duplicate_count = 0
                    seen_record_ids: set[UUID] = set()
                    record_errors: list[str] = []
                    async with self._sessions() as session:
                        try:
                            for page in crawl_result.pages:
                                try:
                                    normalized = normalize_record(
                                        page.data, configuration.field_formats
                                    )
                                    evidence = {
                                        key: [item.model_dump(mode="json") for item in items]
                                        for key, items in page.evidence.items()
                                    }
                                    record_id, inserted = await upsert_record(
                                        session,
                                        job_id=job_id,
                                        run_id=run_id,
                                        source_url=page.final_url,
                                        canonical_source_url=normalize_url(page.final_url),
                                        data=normalized,
                                        evidence=evidence,
                                        schema_version=version.version_number,
                                        identity_fields=configuration.identity_fields,
                                    )
                                    if inserted and record_id not in seen_record_ids:
                                        inserted_count += 1
                                    else:
                                        duplicate_count += 1
                                    seen_record_ids.add(record_id)
                                except ValueError as exc:
                                    record_errors.append(str(exc)[:500])
                            await session.commit()
                        except Exception:
                            await session.rollback()
                            raise

                    finished = utc_now()
                    partial = bool(crawl_result.errors or record_errors)
                    error_message = None
                    if partial:
                        error_message = (
                            f"{len(crawl_result.errors)} page failure(s), "
                            f"{len(record_errors)} record validation failure(s)"
                        )
                    return await self._transition(
                        run_id,
                        RunStatus.PARTIALLY_SUCCEEDED if partial else RunStatus.SUCCEEDED,
                        finished_at=finished,
                        duration_ms=max(0, int((finished - started).total_seconds() * 1000)),
                        pages_processed=len(crawl_result.pages),
                        records_extracted=len(crawl_result.pages),
                        records_inserted=inserted_count,
                        duplicates_skipped=duplicate_count,
                        error_code="partial_failure" if partial else None,
                        error_message=error_message,
                    )
        except asyncio.CancelledError:
            try:
                finished = utc_now()
                await self._transition(
                    run_id,
                    RunStatus.CANCELLED,
                    finished_at=finished,
                    duration_ms=max(0, int((finished - started).total_seconds() * 1000)),
                    error_code="request_cancelled",
                    error_message="manual execution request was cancelled",
                )
            finally:
                raise
        except Exception as exc:
            return await self._mark_failed(run_id, exc, started)

    async def get(self, run_id: UUID) -> ScrapingRun:
        async with self._sessions() as session:
            run = await session.get(ScrapingRun, run_id)
            if run is None:
                raise ResourceNotFoundError("scraping run was not found")
            return run

    async def reconcile_stale(self, older_than_seconds: int) -> int:
        cutoff = utc_now() - timedelta(seconds=older_than_seconds)
        async with self._sessions() as session:
            result = cast(
                CursorResult[Any],
                await session.execute(
                    update(ScrapingRun)
                    .where(
                        ScrapingRun.status.in_([RunStatus.PENDING.value, RunStatus.RUNNING.value]),
                        ScrapingRun.updated_at < cutoff,
                    )
                    .values(
                        status=RunStatus.FAILED.value,
                        finished_at=utc_now(),
                        updated_at=utc_now(),
                        error_code="stale_process_run",
                        error_message="execution was reconciled after process interruption",
                    )
                ),
            )
            await session.commit()
            return int(result.rowcount or 0)


async def list_runs(
    session: AsyncSession,
    *,
    page: int,
    page_size: int,
    job_id: UUID | None,
    status: str | None,
    sort: str,
    order: str,
) -> tuple[list[ScrapingRun], int]:
    from sqlalchemy import func

    statement = select(ScrapingRun)
    count_statement = select(func.count()).select_from(ScrapingRun)
    conditions = []
    if job_id is not None:
        conditions.append(ScrapingRun.job_id == job_id)
    if status is not None:
        conditions.append(ScrapingRun.status == status)
    if conditions:
        statement = statement.where(*conditions)
        count_statement = count_statement.where(*conditions)
    columns = {
        "created_at": ScrapingRun.created_at,
        "started_at": ScrapingRun.started_at,
        "status": ScrapingRun.status,
    }
    column = columns[sort]
    statement = statement.order_by(
        column.asc() if order == "asc" else column.desc(), ScrapingRun.id
    )
    statement = statement.offset((page - 1) * page_size).limit(page_size)
    return list((await session.scalars(statement)).all()), int(
        await session.scalar(count_statement) or 0
    )
