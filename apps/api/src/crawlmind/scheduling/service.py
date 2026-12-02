"""Schedule CRUD and idempotent due-occurrence dispatch."""

import builtins
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from crawlmind.ai.admission import admit_job_ai
from crawlmind.ai.provider import AIError
from crawlmind.auth.ownership import admit_run, lock_active_owner, owned_jobs
from crawlmind.config import Settings
from crawlmind.database.models import (
    RunStatus,
    Schedule,
    ScheduleOccurrence,
    ScrapingJob,
    ScrapingJobVersion,
    ScrapingRun,
    TriggerType,
    utc_now,
)
from crawlmind.execution.coordinator import add_execution_event, submission_fingerprint
from crawlmind.jobs.errors import ResourceConflictError, ResourceNotFoundError
from crawlmind.recovery.repository import guard_job_verification
from crawlmind.scheduling.schemas import ScheduleCreate, SchedulePatch, next_cron_time

ACTIVE = (
    RunStatus.PENDING.value,
    RunStatus.QUEUED.value,
    RunStatus.RUNNING.value,
    RunStatus.RETRYING.value,
)


class ScheduleService:
    def __init__(self, session: AsyncSession, settings: Settings) -> None:
        self._session = session
        self._settings = settings

    def _validate_interval(self, cron: str, timezone: str) -> None:
        now = utc_now()
        first = next_cron_time(cron, timezone, now)
        second = next_cron_time(cron, timezone, first)
        if (second - first).total_seconds() < self._settings.minimum_schedule_interval_seconds:
            raise ValueError("schedule interval is shorter than the configured minimum")

    async def create(self, payload: ScheduleCreate) -> Schedule:
        job = await self._session.get(ScrapingJob, payload.job_id, with_for_update=True)
        if job is None:
            raise ResourceNotFoundError("scraping job was not found")
        if job.archived_at is not None or not job.enabled:
            raise ResourceConflictError("scraping job is disabled or archived")
        if job.owner_id is not None:
            await lock_active_owner(self._session, job.owner_id)
            owned_count = await self._session.scalar(
                select(func.count())
                .select_from(Schedule)
                .where(
                    Schedule.job_id.in_(owned_jobs(job.owner_id)), Schedule.archived_at.is_(None)
                )
            )
            if int(owned_count or 0) >= self._settings.max_schedules_per_user:
                raise ResourceConflictError("schedule limit reached for this account")
        count = int(
            await self._session.scalar(
                select(func.count())
                .select_from(Schedule)
                .where(Schedule.job_id == job.id, Schedule.archived_at.is_(None))
            )
            or 0
        )
        if count >= self._settings.max_schedules_per_job:
            raise ResourceConflictError("maximum schedules per job reached")
        self._validate_interval(payload.cron_expression, payload.timezone)
        schedule = Schedule(
            **payload.model_dump(mode="python"),
            next_run_at=next_cron_time(payload.cron_expression, payload.timezone, utc_now()),
        )
        self._session.add(schedule)
        await self._session.commit()
        await self._session.refresh(schedule)
        return schedule

    async def get(self, schedule_id: UUID) -> Schedule:
        schedule = await self._session.get(Schedule, schedule_id)
        if schedule is None or schedule.archived_at is not None:
            raise ResourceNotFoundError("schedule was not found")
        return schedule

    async def list(
        self, page: int, page_size: int, job_id: UUID | None, *, owner_id: UUID | None = None
    ) -> tuple[builtins.list[Schedule], int]:
        condition: builtins.list[Any] = [Schedule.archived_at.is_(None)]
        if owner_id is not None:
            condition.append(Schedule.job_id.in_(owned_jobs(owner_id)))
        if job_id is not None:
            condition.append(Schedule.job_id == job_id)
        statement = (
            select(Schedule)
            .where(*condition)
            .order_by(Schedule.created_at.desc(), Schedule.id)
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        total = await self._session.scalar(
            select(func.count()).select_from(Schedule).where(*condition)
        )
        return list((await self._session.scalars(statement)).all()), int(total or 0)

    async def update(self, schedule_id: UUID, payload: SchedulePatch) -> Schedule:
        schedule = await self.get(schedule_id)
        values = payload.model_dump(exclude_none=True)
        cron = str(values.get("cron_expression", schedule.cron_expression))
        timezone = str(values.get("timezone", schedule.timezone))
        self._validate_interval(cron, timezone)
        for name, value in values.items():
            setattr(schedule, name, value)
        schedule.next_run_at = next_cron_time(cron, timezone, utc_now())
        schedule.updated_at = utc_now()
        await self._session.commit()
        await self._session.refresh(schedule)
        return schedule

    async def set_enabled(self, schedule_id: UUID, enabled: bool) -> Schedule:
        schedule = await self.get(schedule_id)
        schedule.enabled = enabled
        schedule.updated_at = utc_now()
        if enabled:
            schedule.next_run_at = next_cron_time(
                schedule.cron_expression, schedule.timezone, utc_now()
            )
        await self._session.commit()
        await self._session.refresh(schedule)
        return schedule

    async def archive(self, schedule_id: UUID) -> None:
        schedule = await self.get(schedule_id)
        schedule.enabled = False
        schedule.archived_at = utc_now()
        schedule.updated_at = utc_now()
        await self._session.commit()

    async def trigger(self, schedule_id: UUID) -> Schedule:
        schedule = await self.get(schedule_id)
        now = utc_now()
        active = await self._session.scalar(
            select(ScrapingRun.id).where(
                ScrapingRun.job_id == schedule.job_id,
                ScrapingRun.status.in_(ACTIVE),
            )
        )
        if active is not None:
            self._session.add(
                ScheduleOccurrence(
                    schedule_id=schedule.id,
                    scheduled_for=now,
                    status="skipped",
                    reason="active execution overlap",
                )
            )
        else:
            await _create_scheduled_run(
                self._session,
                schedule,
                now,
                occurrence_status="created",
                settings=self._settings,
            )
        await self._session.commit()
        await self._session.refresh(schedule)
        return schedule

    async def occurrences(
        self, schedule_id: UUID, page: int, page_size: int
    ) -> tuple[builtins.list[ScheduleOccurrence], int]:
        await self.get(schedule_id)
        condition = ScheduleOccurrence.schedule_id == schedule_id
        items = list(
            (
                await self._session.scalars(
                    select(ScheduleOccurrence)
                    .where(condition)
                    .order_by(ScheduleOccurrence.scheduled_for.desc())
                    .offset((page - 1) * page_size)
                    .limit(page_size)
                )
            ).all()
        )
        total = int(
            await self._session.scalar(
                select(func.count()).select_from(ScheduleOccurrence).where(condition)
            )
            or 0
        )
        return items, total


async def _create_scheduled_run(
    session: AsyncSession,
    schedule: Schedule,
    scheduled_for: datetime,
    *,
    occurrence_status: str,
    settings: Settings,
) -> ScrapingRun:
    job = await session.scalar(
        select(ScrapingJob).where(ScrapingJob.id == schedule.job_id).with_for_update()
    )
    if job is None or job.archived_at is not None or not job.enabled:
        raise ResourceConflictError("scheduled job is disabled or archived")
    await guard_job_verification(session, job.id)
    if not await admit_run(session, job, settings):
        raise ResourceConflictError("account cannot admit another execution")
    version = await session.scalar(
        select(ScrapingJobVersion).where(
            ScrapingJobVersion.job_id == job.id,
            ScrapingJobVersion.version_number == job.current_version,
        )
    )
    if version is None:
        raise ResourceConflictError("scheduled job configuration version is missing")
    await admit_job_ai(session, version, settings)
    run = ScrapingRun(
        job_id=job.id,
        job_version_id=version.id,
        status=RunStatus.PENDING.value,
        trigger_type=TriggerType.SCHEDULED.value,
        correlation_id=f"schedule:{schedule.id}:{scheduled_for.isoformat()}"[:100],
        submission_fingerprint=submission_fingerprint(
            job.id, version.id, TriggerType.SCHEDULED.value
        ),
        maximum_attempts=settings.maximum_execution_attempts,
    )
    session.add(run)
    await session.flush()
    add_execution_event(session, run)
    session.add(
        ScheduleOccurrence(
            schedule_id=schedule.id,
            scheduled_for=scheduled_for,
            status=occurrence_status,
            run_id=run.id,
        )
    )
    schedule.last_run_id = run.id
    schedule.last_run_at = scheduled_for
    return run


class ScheduleDispatcher:
    def __init__(self, sessions: async_sessionmaker[AsyncSession], settings: Settings) -> None:
        self._sessions = sessions
        self._settings = settings

    async def dispatch_due(self) -> int:
        now = utc_now()
        created = 0
        async with self._sessions() as session:
            schedules = list(
                (
                    await session.scalars(
                        select(Schedule)
                        .where(
                            Schedule.enabled.is_(True),
                            Schedule.archived_at.is_(None),
                            Schedule.next_run_at <= now,
                        )
                        .order_by(Schedule.next_run_at)
                        .limit(self._settings.max_schedule_occurrences_per_tick)
                        .with_for_update(skip_locked=True)
                    )
                ).all()
            )
            for schedule in schedules:
                scheduled_for = schedule.next_run_at
                if scheduled_for is None:
                    continue
                existing = await session.scalar(
                    select(ScheduleOccurrence).where(
                        ScheduleOccurrence.schedule_id == schedule.id,
                        ScheduleOccurrence.scheduled_for == scheduled_for,
                    )
                )
                if existing is not None:
                    schedule.next_run_at = next_cron_time(
                        schedule.cron_expression, schedule.timezone, scheduled_for
                    )
                    continue
                active = await session.scalar(
                    select(ScrapingRun.id).where(
                        ScrapingRun.job_id == schedule.job_id,
                        ScrapingRun.status.in_(ACTIVE),
                    )
                )
                late = now - scheduled_for > timedelta(seconds=schedule.misfire_grace_seconds)
                if active is not None:
                    session.add(
                        ScheduleOccurrence(
                            schedule_id=schedule.id,
                            scheduled_for=scheduled_for,
                            status="skipped",
                            reason="active execution overlap",
                        )
                    )
                elif late and schedule.misfire_policy == "skip":
                    session.add(
                        ScheduleOccurrence(
                            schedule_id=schedule.id,
                            scheduled_for=scheduled_for,
                            status="skipped",
                            reason="outside misfire grace period",
                        )
                    )
                else:
                    try:
                        await _create_scheduled_run(
                            session,
                            schedule,
                            scheduled_for,
                            occurrence_status="coalesced" if late else "created",
                            settings=self._settings,
                        )
                    except (AIError, ResourceConflictError) as exc:
                        session.add(
                            ScheduleOccurrence(
                                schedule_id=schedule.id,
                                scheduled_for=scheduled_for,
                                status="skipped",
                                reason=exc.code,
                            )
                        )
                    else:
                        created += 1
                base = now if late else scheduled_for
                schedule.next_run_at = next_cron_time(
                    schedule.cron_expression, schedule.timezone, base
                )
                schedule.updated_at = now
            await session.commit()
        return created
