"""Bounded request-scoped manual execution reusable by future workers."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import AbstractAsyncContextManager, asynccontextmanager, suppress
from datetime import datetime, timedelta
from typing import Any, Protocol, cast
from uuid import UUID, uuid4

from redis.asyncio import Redis
from sqlalchemy import select, update
from sqlalchemy.engine import CursorResult
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.sql.elements import ColumnElement

from crawlmind.ai.job_extraction import JobAIExtraction
from crawlmind.ai.provider import AIError
from crawlmind.auth.ownership import admit_run, owned_jobs
from crawlmind.config import Settings
from crawlmind.database.models import (
    AttemptStatus,
    DeadLetterTask,
    ExecutionAttempt,
    RunStatus,
    ScrapingJob,
    ScrapingJobVersion,
    ScrapingRun,
    utc_now,
)
from crawlmind.execution.coordinator import (
    ExecutionCoordinator,
    ExecutionOwnership,
    add_execution_event,
)
from crawlmind.execution.retry_policy import (
    RetryableExecutionError,
    classify_error,
    retry_delay_seconds,
)
from crawlmind.jobs.errors import ResourceConflictError, ResourceNotFoundError
from crawlmind.jobs.schemas import JobExecutionConfiguration
from crawlmind.jobs.status import validate_transition
from crawlmind.records.normalization import normalize_record
from crawlmind.records.service import upsert_record
from crawlmind.recovery.inspection import (
    ExtractionInspectionFailure,
    Inspection,
    prepare_inspection,
)
from crawlmind.recovery.repository import guard_job_verification
from crawlmind.scraping.auto import AutomaticScraper
from crawlmind.scraping.base import Scraper
from crawlmind.scraping.browser import BrowserScraper
from crawlmind.scraping.crawler import Crawler
from crawlmind.scraping.errors import UnsafeUrlError
from crawlmind.scraping.http import HttpScraper
from crawlmind.scraping.models import CrawlRequest, ExtractionSchema, ScrapeRequest
from crawlmind.scraping.rate_limit import DomainRateLimiter, RateLimiter, ValkeyDomainRateLimiter
from crawlmind.scraping.robots import HttpRobotsChecker
from crawlmind.scraping.security import UrlSafetyPolicy, normalize_url
from crawlmind.scraping.transport import checked_http_client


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
        if configured_hosts and settings.allowed_hosts:
            overlap = {
                left if left.endswith(f".{right}") else right
                for left in configured_hosts
                for right in settings.allowed_hosts
                if left == right or left.endswith(f".{right}") or right.endswith(f".{left}")
            }
            if not overlap:
                raise UnsafeUrlError("job destination is outside the current global allowlist")
            configured_hosts = frozenset(overlap)
        policy = UrlSafetyPolicy(allowed_hosts=configured_hosts or settings.allowed_hosts)
        client = checked_http_client(policy)
        valkey: Redis | None = None
        limiter: RateLimiter = DomainRateLimiter()
        if settings.distributed_rate_limiting and settings.broker_url is not None:
            valkey = Redis.from_url(settings.broker_url.get_secret_value())
            limiter = ValkeyDomainRateLimiter(valkey)
        robots = HttpRobotsChecker(client, policy)
        http = HttpScraper(
            policy,
            client=client,
            robots=robots,
            user_agent=settings.http_user_agent,
            rate_limiter=limiter,
        )
        browser = BrowserScraper(
            policy,
            robots=robots,
            user_agent=settings.http_user_agent,
            rate_limiter=limiter,
        )
        try:
            yield AutomaticScraper(http, browser)
        finally:
            await client.aclose()
            if valkey is not None:
                await valkey.aclose()

    return context


def build_crawl_request(
    settings: Settings,
    config: JobExecutionConfiguration,
    url: str,
    extraction: ExtractionSchema | None,
) -> CrawlRequest:
    return CrawlRequest(
        scrape=ScrapeRequest(
            url=url,
            extraction=extraction,
            render_mode=config.render_mode,
            timeout_seconds=min(config.request_timeout_seconds, settings.default_timeout_seconds),
            max_response_bytes=settings.max_response_bytes,
            max_retries=config.retry_limit,
            requests_per_second=min(
                config.requests_per_second, settings.default_requests_per_second
            ),
            respect_robots_txt=True,
        ),
        max_depth=config.pagination.crawl_depth,
        max_pages=config.pagination.max_pages,
        concurrency=config.concurrency_limit,
        link_selector=config.pagination.link_selector,
        same_domain=config.pagination.same_domain,
    )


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
        self._coordinator = ExecutionCoordinator(session_factory, settings)

    async def _load_job_version(
        self, session: AsyncSession, job_id: UUID
    ) -> tuple[ScrapingJob, ScrapingJobVersion]:
        job = await session.get(ScrapingJob, job_id, with_for_update=True)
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
            await guard_job_verification(session, job.id)
            if not await admit_run(session, job, self._settings):
                raise ResourceConflictError("account cannot admit another execution")
            if version.configuration.get("extraction_strategy") in {"ai", "hybrid"}:
                raise ResourceConflictError("AI job versions must use asynchronous enqueue")
            run = ScrapingRun(
                job_id=job.id,
                job_version_id=version.id,
                status=RunStatus.PENDING.value,
                trigger_type="manual",
                correlation_id=request_id[:100],
                maximum_attempts=1,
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
        ownership: ExecutionOwnership | None = None,
        attempt_status: AttemptStatus | None = None,
        ai: JobAIExtraction | None = None,
        **values: object,
    ) -> ScrapingRun:
        async with self._sessions() as session:
            run = await session.scalar(
                select(ScrapingRun).where(ScrapingRun.id == run_id).with_for_update()
            )
            if run is None:
                raise ResourceNotFoundError("scraping run was not found")
            if ownership is not None:
                await self._coordinator.assert_ownership(session, ownership)
            await self._apply_transition(session, run, target, ownership, attempt_status, **values)
            if ai is not None:
                session.add(ai.audit(run, target.value))
            await session.commit()
            return run

    @staticmethod
    async def _apply_transition(
        session: AsyncSession,
        run: ScrapingRun,
        target: RunStatus,
        ownership: ExecutionOwnership | None,
        attempt_status: AttemptStatus | None,
        **values: object,
    ) -> None:
        validate_transition(run.status, target)
        run.status = target.value
        run.updated_at = utc_now()
        for name, value in values.items():
            setattr(run, name, value)
        if ownership is not None and attempt_status is not None:
            attempt = await session.get(ExecutionAttempt, ownership.attempt_id)
            if attempt is None:
                raise ResourceConflictError("execution attempt was not found")
            attempt.status = attempt_status.value
            attempt.finished_at = utc_now()
            attempt.duration_ms = max(
                0, int((attempt.finished_at - attempt.started_at).total_seconds() * 1000)
            )
            run.active_attempt_id = None

    async def _mark_failed(
        self,
        run_id: UUID,
        exc: BaseException,
        started_at: datetime,
        ownership: ExecutionOwnership | None = None,
        ai: JobAIExtraction | None = None,
        inspection: Inspection | None = None,
    ) -> ScrapingRun:
        finished = utc_now()
        duration = max(0, int((finished - started_at).total_seconds() * 1000))
        message = (
            "manual execution exceeded its time limit"
            if isinstance(exc, TimeoutError)
            else f"manual execution failed with {type(exc).__name__}"
        )
        if ownership is not None:
            classification = classify_error(exc)
            async with self._sessions() as session:
                run = await self._coordinator.assert_ownership(session, ownership)
                if run.cancellation_requested_at is not None:
                    await self._apply_transition(
                        session,
                        run,
                        RunStatus.CANCELLED,
                        ownership,
                        AttemptStatus.CANCELLED,
                        finished_at=finished,
                        duration_ms=duration,
                        error_code="cancellation_requested",
                        error_message="execution was cancelled cooperatively",
                    )
                    if ai is not None:
                        session.add(ai.audit(run, "cancelled"))
                    await session.commit()
                    return run
                attempt = await session.get(ExecutionAttempt, ownership.attempt_id)
                if attempt is None:
                    raise ResourceConflictError("execution attempt was not found")
                attempt.status = AttemptStatus.FAILED.value
                attempt.finished_at = finished
                attempt.duration_ms = duration
                attempt.error_code = (
                    exc.code if isinstance(exc, AIError) else type(exc).__name__[:100]
                )
                if isinstance(exc, AIError):
                    message = str(exc)
                if isinstance(exc, ExtractionInspectionFailure):
                    attempt.error_code = "extraction_inspection_failed"
                    message = "deterministic inspection rejected the extracted records"
                if ai is not None:
                    session.add(ai.audit(run, "failed", exc if isinstance(exc, AIError) else None))
                attempt.error_message = message[:2000]
                attempt.retryable = classification.retryable
                if classification.retryable and ownership.attempt_number < run.maximum_attempts:
                    delay = retry_delay_seconds(
                        attempt_number=ownership.attempt_number,
                        base_delay=self._settings.retry_base_delay_seconds,
                        maximum_delay=self._settings.retry_max_delay_seconds,
                        stable_key=str(run.id),
                    )
                    run.status = RunStatus.RETRYING.value
                    run.retry_count += 1
                    run.retry_reason = classification.category
                    run.next_retry_at = finished + timedelta(seconds=delay)
                    run.error_code = attempt.error_code
                    run.error_message = attempt.error_message
                    run.active_attempt_id = None
                    add_execution_event(session, run, available_at=run.next_retry_at)
                else:
                    run.status = RunStatus.FAILED.value
                    run.finished_at = finished
                    run.duration_ms = duration
                    run.error_code = attempt.error_code
                    run.error_message = attempt.error_message
                    run.active_attempt_id = None
                    session.add(
                        DeadLetterTask(
                            run_id=run.id,
                            execution_attempt_id=attempt.id,
                            task_id=attempt.task_id,
                            failure_category=classification.category,
                            error_code=attempt.error_code,
                            error_message=attempt.error_message,
                            attempt_count=ownership.attempt_number,
                            status="open",
                        )
                    )
                run.updated_at = finished
                if inspection is not None:
                    await inspection.persist(session, run, self._settings, save_profiles=False)
                await session.commit()
                await session.refresh(run)
                return run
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
        ownership = await self._coordinator.claim(
            run_id, task_id=f"manual:{run_id}:{uuid4()}", worker_id="api-manual"
        )
        if ownership is None:
            raise ResourceConflictError("manual execution could not claim its run")
        return await self._execute_prepared(run_id, version, ownership, manual=True)

    async def execute_distributed(
        self, run_id: UUID, *, task_id: str, worker_id: str
    ) -> ScrapingRun:
        ownership = await self._coordinator.claim(run_id, task_id=task_id, worker_id=worker_id)
        if ownership is None:
            return await self.get(run_id)
        async with self._sessions() as session:
            run = await session.get(ScrapingRun, run_id)
            if run is None:
                raise ResourceNotFoundError("scraping run was not found")
            version = await session.get(ScrapingJobVersion, run.job_version_id)
            if version is None:
                raise ResourceConflictError("scraping run configuration version is missing")
        return await self._execute_prepared(run_id, version, ownership, manual=False)

    async def _heartbeat_loop(self, ownership: ExecutionOwnership) -> None:
        while True:
            await asyncio.sleep(self._settings.heartbeat_interval_seconds)
            if not await self._coordinator.heartbeat(ownership):
                return

    async def _execute_prepared(
        self,
        run_id: UUID,
        version: ScrapingJobVersion,
        ownership: ExecutionOwnership,
        *,
        manual: bool,
    ) -> ScrapingRun:
        started = utc_now()
        heartbeat = asyncio.create_task(self._heartbeat_loop(ownership))
        ai = None
        inspection = None
        try:
            async with asyncio.timeout(self._settings.max_execution_seconds):
                async with self._semaphore:
                    config_data = dict(version.configuration)
                    target_url = str(config_data.pop("target_url"))
                    configuration = JobExecutionConfiguration.model_validate(config_data)
                    extraction = ExtractionSchema.model_validate(version.extraction_schema)
                    if configuration.extraction_strategy != "deterministic":
                        ai = JobAIExtraction(self._settings, configuration, extraction)
                    inspection = await prepare_inspection(
                        self._sessions, self._settings, version, run_id, configuration
                    )
                    crawl_request = build_crawl_request(
                        self._settings,
                        configuration,
                        target_url,
                        extraction if ai is None and inspection is None else None,
                    )
                    if inspection is not None and inspection.verifying:
                        crawl_request.max_pages = min(
                            crawl_request.max_pages, self._settings.recovery_max_pages
                        )
                    async with self._scrapers(configuration) as scraper:
                        crawl_result = await Crawler(scraper).crawl(
                            crawl_request,
                            cancellation_check=lambda: self._coordinator.cancellation_requested(
                                ownership
                            ),
                        )
                    http_pages = sum(page.scraper == "http" for page in crawl_result.pages)
                    browser_pages = sum(page.scraper == "browser" for page in crawl_result.pages)
                    if inspection is not None:
                        had_documents = bool(crawl_result.pages)
                        crawl_result = inspection.apply(crawl_result, extraction, configuration)
                        if not crawl_result.pages and (had_documents or inspection.verifying):
                            raise ExtractionInspectionFailure("no validated records")
                    if ai is not None:
                        crawl_result = await ai.apply(
                            crawl_result,
                            self._sessions,
                            lambda: self._coordinator.cancellation_requested(ownership),
                        )
                    if not crawl_result.pages:
                        failures = " ".join(crawl_result.errors.values())
                        permanent_markers = (
                            "UnsafeUrlError",
                            "RobotsDeniedError",
                            "MissingRequiredFieldError",
                            "ExtractionError",
                            "ValidationError",
                            "ValueError",
                        )
                        if any(marker in failures for marker in permanent_markers):
                            raise ValueError("page requests failed policy or extraction validation")
                        raise RetryableExecutionError(
                            f"all {max(1, len(crawl_result.errors))} page request(s) failed"
                        )

                    inserted_count = 0
                    duplicate_count = 0
                    seen_record_ids: set[UUID] = set()
                    record_errors: list[str] = []
                    async with self._sessions() as session:
                        try:
                            owned_run = await self._coordinator.assert_ownership(session, ownership)
                            if owned_run.cancellation_requested_at is not None:
                                raise asyncio.CancelledError
                            for page in crawl_result.pages:
                                try:
                                    normalized = (
                                        page.data
                                        if ai is not None or inspection is not None
                                        else normalize_record(
                                            page.data, configuration.field_formats
                                        )
                                    )
                                    evidence = {
                                        key: [item.model_dump(mode="json") for item in items]
                                        for key, items in page.evidence.items()
                                    }
                                    record_id, inserted = await upsert_record(
                                        session,
                                        job_id=version.job_id,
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
                            await self._coordinator.assert_ownership(session, ownership)
                            finished = utc_now()
                            partial = bool(crawl_result.errors or record_errors)
                            error_message = (
                                f"{len(crawl_result.errors)} page failure(s), "
                                f"{len(record_errors)} record validation failure(s)"
                                if partial
                                else None
                            )
                            await self._apply_transition(
                                session,
                                owned_run,
                                RunStatus.PARTIALLY_SUCCEEDED if partial else RunStatus.SUCCEEDED,
                                ownership,
                                AttemptStatus.SUCCEEDED,
                                finished_at=finished,
                                duration_ms=max(
                                    0, int((finished - started).total_seconds() * 1000)
                                ),
                                pages_processed=len({p.final_url for p in crawl_result.pages})
                                if inspection is not None
                                else len(crawl_result.pages),
                                http_pages=http_pages,
                                browser_pages=browser_pages,
                                records_extracted=len(crawl_result.pages),
                                records_inserted=inserted_count,
                                duplicates_skipped=duplicate_count,
                                error_code="partial_failure" if partial else None,
                                error_message=error_message,
                            )
                            if ai is not None:
                                session.add(ai.audit(owned_run, "succeeded"))
                            if inspection is not None:
                                await inspection.persist(
                                    session,
                                    owned_run,
                                    self._settings,
                                    save_profiles=not record_errors,
                                )
                            await session.commit()
                            return owned_run
                        except Exception:
                            await session.rollback()
                            raise

        except asyncio.CancelledError:
            try:
                finished = utc_now()
                cancelled = await self._transition(
                    run_id,
                    RunStatus.CANCELLED,
                    ownership=ownership,
                    attempt_status=AttemptStatus.CANCELLED,
                    ai=ai,
                    finished_at=finished,
                    duration_ms=max(0, int((finished - started).total_seconds() * 1000)),
                    error_code="cancellation_requested",
                    error_message="execution was cancelled cooperatively",
                )
                if not manual:
                    return cancelled
            finally:
                if manual:
                    raise
        except Exception as exc:
            return await self._mark_failed(run_id, exc, started, ownership, ai, inspection)
        finally:
            heartbeat.cancel()
            with suppress(asyncio.CancelledError):
                await heartbeat

        return await self.get(run_id)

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
                        ScrapingRun.active_attempt_id.is_(None),
                        ScrapingRun.trigger_type == "manual",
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
    owner_id: UUID | None = None,
    trigger_type: str | None = None,
    created_after: datetime | None = None,
    created_before: datetime | None = None,
    version_number: int | None = None,
) -> tuple[list[ScrapingRun], int]:
    from sqlalchemy import func

    statement = select(ScrapingRun)
    count_statement = select(func.count()).select_from(ScrapingRun)
    conditions: list[ColumnElement[bool]] = []
    if owner_id is not None:
        conditions.append(ScrapingRun.job_id.in_(owned_jobs(owner_id)))
    if trigger_type is not None:
        conditions.append(ScrapingRun.trigger_type == trigger_type)
    if created_after is not None:
        conditions.append(ScrapingRun.created_at >= created_after)
    if created_before is not None:
        conditions.append(ScrapingRun.created_at < created_before)
    if version_number is not None:
        conditions.append(
            ScrapingRun.job_version_id.in_(
                select(ScrapingJobVersion.id).where(
                    ScrapingJobVersion.version_number == version_number
                )
            )
        )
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
