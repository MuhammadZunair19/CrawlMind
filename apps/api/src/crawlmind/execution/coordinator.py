"""PostgreSQL-authoritative submission, leases, fencing, and cancellation."""

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from crawlmind.ai.admission import admit_job_ai
from crawlmind.auth.ownership import admit_run, owner_enabled
from crawlmind.config import Settings
from crawlmind.database.models import (
    AttemptStatus,
    ExecutionAttempt,
    OutboxStatus,
    RunStatus,
    ScrapingJob,
    ScrapingJobVersion,
    ScrapingRun,
    TaskOutbox,
    TriggerType,
    utc_now,
)
from crawlmind.jobs.errors import ResourceConflictError, ResourceNotFoundError
from crawlmind.recovery.repository import guard_job_verification

_KEY_PATTERN = re.compile(r"^[\x21-\x7e]{1,200}$")
TERMINAL_STATUSES = frozenset(
    {
        RunStatus.SUCCEEDED.value,
        RunStatus.PARTIALLY_SUCCEEDED.value,
        RunStatus.FAILED.value,
        RunStatus.CANCELLED.value,
    }
)


@dataclass(frozen=True, slots=True)
class ExecutionOwnership:
    run_id: UUID
    attempt_id: UUID
    fencing_token: int
    attempt_number: int


def validate_idempotency_key(value: str | None) -> str | None:
    if value is None:
        return None
    if not _KEY_PATTERN.fullmatch(value):
        raise ValueError("Idempotency-Key must be 1-200 visible ASCII characters")
    return value


def submission_fingerprint(job_id: UUID, version_id: UUID, trigger_type: str) -> str:
    value = json.dumps(
        {"job_id": str(job_id), "version_id": str(version_id), "trigger_type": trigger_type},
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(value.encode()).hexdigest()


def add_execution_event(
    session: AsyncSession, run: ScrapingRun, *, available_at: datetime | None = None
) -> TaskOutbox:
    generation = run.retry_count
    event = TaskOutbox(
        run_id=run.id,
        event_key=f"run:{run.id}:generation:{generation}",
        event_type="execute_run",
        payload={"run_id": str(run.id)},
        status=OutboxStatus.PENDING.value,
        available_at=available_at or utc_now(),
    )
    session.add(event)
    return event


async def queue_version(
    session: AsyncSession,
    settings: Settings,
    job: ScrapingJob,
    version: ScrapingJobVersion,
    *,
    correlation_id: str,
    idempotency_key: str | None = None,
    trigger_type: TriggerType = TriggerType.ASYNC,
) -> ScrapingRun:
    """Admit a pinned version while holding the job lock, with its first outbox event."""
    if job.archived_at is not None or not job.enabled or version.job_id != job.id:
        raise ResourceConflictError("scraping job or version is unavailable")
    await guard_job_verification(session, job.id)
    if not await admit_run(session, job, settings):
        raise ResourceConflictError("account cannot admit another execution")
    await admit_job_ai(session, version, settings)
    run = ScrapingRun(
        job_id=job.id,
        job_version_id=version.id,
        status=RunStatus.PENDING.value,
        trigger_type=trigger_type.value,
        correlation_id=correlation_id[:100],
        idempotency_key=idempotency_key,
        submission_fingerprint=submission_fingerprint(job.id, version.id, trigger_type.value),
        maximum_attempts=settings.maximum_execution_attempts,
    )
    session.add(run)
    await session.flush()
    add_execution_event(session, run)
    return run


def cancel_scraping_run(run: ScrapingRun) -> None:
    if run.status in TERMINAL_STATUSES:
        return
    now = utc_now()
    run.cancellation_requested_at = now
    if run.status in {RunStatus.PENDING.value, RunStatus.QUEUED.value, RunStatus.RETRYING.value}:
        run.status = RunStatus.CANCELLED.value
        run.finished_at = now
        run.active_attempt_id = None


class ExecutionCoordinator:
    def __init__(self, sessions: async_sessionmaker[AsyncSession], settings: Settings) -> None:
        self._sessions = sessions
        self._settings = settings

    async def submit(
        self,
        job_id: UUID,
        *,
        correlation_id: str,
        idempotency_key: str | None,
        trigger_type: TriggerType = TriggerType.ASYNC,
        version_id: UUID | None = None,
    ) -> tuple[ScrapingRun, bool]:
        key = validate_idempotency_key(idempotency_key)
        async with self._sessions() as session:
            job = await session.scalar(
                select(ScrapingJob).where(ScrapingJob.id == job_id).with_for_update()
            )
            if job is None:
                raise ResourceNotFoundError("scraping job was not found")
            if job.archived_at is not None or not job.enabled:
                raise ResourceConflictError("scraping job is disabled or archived")
            version = await session.scalar(
                select(ScrapingJobVersion).where(
                    ScrapingJobVersion.job_id == job.id,
                    ScrapingJobVersion.id == version_id
                    if version_id
                    else ScrapingJobVersion.version_number == job.current_version,
                )
            )
            if version is None:
                raise ResourceConflictError("scraping job configuration version is missing")
            fingerprint = submission_fingerprint(job.id, version.id, trigger_type.value)
            if key is not None:
                existing = await session.scalar(
                    select(ScrapingRun).where(
                        ScrapingRun.job_id == job.id, ScrapingRun.idempotency_key == key
                    )
                )
                if existing is not None:
                    if existing.submission_fingerprint != fingerprint:
                        raise ResourceConflictError(
                            "Idempotency-Key was already used for a different submission"
                        )
                    return existing, False
            try:
                run = await queue_version(
                    session,
                    self._settings,
                    job,
                    version,
                    correlation_id=correlation_id,
                    idempotency_key=key,
                    trigger_type=trigger_type,
                )
                await session.commit()
            except IntegrityError as exc:
                await session.rollback()
                if key is not None:
                    async with self._sessions() as lookup:
                        existing = await lookup.scalar(
                            select(ScrapingRun).where(
                                ScrapingRun.job_id == job_id,
                                ScrapingRun.idempotency_key == key,
                            )
                        )
                        if existing is not None and existing.submission_fingerprint == fingerprint:
                            return existing, False
                raise ResourceConflictError("this job already has an active execution") from exc
            await session.refresh(run)
            return run, True

    async def claim(
        self, run_id: UUID, *, task_id: str, worker_id: str
    ) -> ExecutionOwnership | None:
        async with self._sessions() as session:
            duplicate = await session.scalar(
                select(ExecutionAttempt).where(ExecutionAttempt.task_id == task_id)
            )
            if duplicate is not None:
                return None
            run = await session.scalar(
                select(ScrapingRun).where(ScrapingRun.id == run_id).with_for_update()
            )
            if run is None or run.status in TERMINAL_STATUSES:
                return None
            now = utc_now()
            if run.cancellation_requested_at is not None:
                run.status = RunStatus.CANCELLED.value
                run.finished_at = now
                run.active_attempt_id = None
                await session.commit()
                return None
            if run.active_attempt_id is not None:
                active = await session.get(ExecutionAttempt, run.active_attempt_id)
                if active is not None and active.status == AttemptStatus.RUNNING.value:
                    if active.lease_expires_at > now:
                        return None
                    active.status = AttemptStatus.LOST.value
                    active.finished_at = now
            job = await session.get(ScrapingJob, run.job_id)
            if job is None or not await owner_enabled(session, job.owner_id):
                run.status = RunStatus.CANCELLED.value
                run.finished_at = now
                run.active_attempt_id = None
                await session.commit()
                return None
            count = int(
                await session.scalar(
                    select(func.count())
                    .select_from(ExecutionAttempt)
                    .where(ExecutionAttempt.run_id == run.id)
                )
                or 0
            )
            if count >= run.maximum_attempts:
                return None
            run.execution_generation += 1
            attempt = ExecutionAttempt(
                id=uuid4(),
                run_id=run.id,
                attempt_number=count + 1,
                task_id=task_id[:200],
                worker_id=worker_id[:200],
                status=AttemptStatus.RUNNING.value,
                started_at=now,
                heartbeat_at=now,
                lease_expires_at=now + timedelta(seconds=self._settings.lease_duration_seconds),
                fencing_token=run.execution_generation,
            )
            session.add(attempt)
            await session.flush()
            run.active_attempt_id = attempt.id
            run.status = RunStatus.RUNNING.value
            run.started_at = run.started_at or now
            run.updated_at = now
            await session.commit()
            return ExecutionOwnership(run.id, attempt.id, attempt.fencing_token, count + 1)

    async def heartbeat(self, ownership: ExecutionOwnership) -> bool:
        async with self._sessions() as session:
            run = await session.scalar(
                select(ScrapingRun).where(ScrapingRun.id == ownership.run_id).with_for_update()
            )
            if not self._owns(run, ownership):
                return False
            attempt = await session.get(ExecutionAttempt, ownership.attempt_id)
            if (
                attempt is None
                or attempt.status != AttemptStatus.RUNNING.value
                or attempt.lease_expires_at <= utc_now()
            ):
                return False
            now = utc_now()
            attempt.heartbeat_at = now
            attempt.lease_expires_at = now + timedelta(
                seconds=self._settings.lease_duration_seconds
            )
            await session.commit()
            return True

    async def cancellation_requested(self, ownership: ExecutionOwnership) -> bool:
        async with self._sessions() as session:
            run = await session.get(ScrapingRun, ownership.run_id)
            return (
                run is None
                or run.cancellation_requested_at is not None
                or not self._owns(run, ownership)
            )

    async def assert_ownership(
        self, session: AsyncSession, ownership: ExecutionOwnership
    ) -> ScrapingRun:
        run = await session.scalar(
            select(ScrapingRun).where(ScrapingRun.id == ownership.run_id).with_for_update()
        )
        if not self._owns(run, ownership):
            raise ResourceConflictError("execution lease is stale or fenced")
        attempt = await session.get(ExecutionAttempt, ownership.attempt_id)
        if attempt is None or attempt.lease_expires_at <= utc_now():
            raise ResourceConflictError("execution lease has expired")
        assert run is not None
        return run

    @staticmethod
    def _owns(run: ScrapingRun | None, ownership: ExecutionOwnership) -> bool:
        return bool(
            run is not None
            and run.active_attempt_id == ownership.attempt_id
            and run.execution_generation == ownership.fencing_token
            and run.status == RunStatus.RUNNING.value
        )

    async def request_cancellation(self, run_id: UUID) -> ScrapingRun:
        async with self._sessions() as session:
            run = await session.scalar(
                select(ScrapingRun).where(ScrapingRun.id == run_id).with_for_update()
            )
            if run is None:
                raise ResourceNotFoundError("scraping run was not found")
            cancel_scraping_run(run)
            await session.commit()
            await session.refresh(run)
            return run
