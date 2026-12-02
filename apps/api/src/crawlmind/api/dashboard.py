"""Account-scoped summary and series for the dashboard."""

from datetime import UTC, date, datetime, time, timedelta
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from crawlmind.api.access import CurrentActor
from crawlmind.api.dependencies import get_session
from crawlmind.auth.ownership import ACTIVE_RUNS, owned_jobs
from crawlmind.database.models import (
    ExtractedRecord,
    RecoveryAttempt,
    RunStatus,
    Schedule,
    ScrapingJob,
    ScrapingRun,
    utc_now,
)
from crawlmind.scheduling.schemas import ScheduleResponse

router = APIRouter(prefix="/dashboard", tags=["dashboard"])
Session = Annotated[AsyncSession, Depends(get_session)]


class Overview(BaseModel):
    total_jobs: int
    successful_runs: int
    failed_runs: int
    records: int
    active_runs: int
    scheduled_jobs: int
    pending_recovery_approvals: int
    recovery_success_rate: float | None
    run_statuses: dict[str, int]


class RunActivity(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    job_id: UUID
    name: str
    status: str
    records_extracted: int
    created_at: datetime


class JobActivity(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    name: str
    target_url: str
    current_version: int
    enabled: bool
    updated_at: datetime


class RecoveryActivity(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    job_id: UUID
    status: str
    failure_category: str
    created_at: datetime


class Activity(BaseModel):
    runs: list[RunActivity]
    jobs: list[JobActivity]
    recoveries: list[RecoveryActivity]
    upcoming_schedules: list[ScheduleResponse]


class DailyExecutions(BaseModel):
    date: date
    succeeded: int = 0
    failed: int = 0
    other: int = 0


@router.get("/overview")
async def overview(actor: CurrentActor, session: Session) -> Overview:
    jobs = owned_jobs(actor.user.id)
    job_count = await session.scalar(
        select(func.count())
        .select_from(ScrapingJob)
        .where(ScrapingJob.owner_id == actor.user.id, ScrapingJob.archived_at.is_(None))
    )
    run_counts = dict(
        (status, count)
        for status, count in (
            await session.execute(
                select(ScrapingRun.status, func.count())
                .where(ScrapingRun.job_id.in_(jobs))
                .group_by(ScrapingRun.status)
            )
        ).all()
    )
    recovery_counts = dict(
        (status, count)
        for status, count in (
            await session.execute(
                select(RecoveryAttempt.status, func.count())
                .where(RecoveryAttempt.job_id.in_(jobs))
                .group_by(RecoveryAttempt.status)
            )
        ).all()
    )
    records = await session.scalar(
        select(func.count()).select_from(ExtractedRecord).where(ExtractedRecord.job_id.in_(jobs))
    )
    scheduled = await session.scalar(
        select(func.count(func.distinct(Schedule.job_id))).where(
            Schedule.job_id.in_(jobs), Schedule.enabled.is_(True), Schedule.archived_at.is_(None)
        )
    )
    terminal = sum(
        recovery_counts.get(status, 0)
        for status in ("recovered", "rolled_back", "failed", "rejected", "cancelled")
    )
    return Overview(
        total_jobs=job_count or 0,
        successful_runs=run_counts.get(RunStatus.SUCCEEDED, 0),
        failed_runs=run_counts.get(RunStatus.FAILED, 0),
        records=records or 0,
        active_runs=sum(run_counts.get(status, 0) for status in ACTIVE_RUNS),
        scheduled_jobs=scheduled or 0,
        pending_recovery_approvals=recovery_counts.get("awaiting_approval", 0),
        recovery_success_rate=recovery_counts.get("recovered", 0) / terminal if terminal else None,
        run_statuses=run_counts,
    )


@router.get("/activity")
async def activity(actor: CurrentActor, session: Session) -> Activity:
    jobs = owned_jobs(actor.user.id)
    runs = (
        (
            await session.execute(
                select(
                    ScrapingRun.id,
                    ScrapingRun.job_id,
                    ScrapingJob.name,
                    ScrapingRun.status,
                    ScrapingRun.records_extracted,
                    ScrapingRun.created_at,
                )
                .join(ScrapingJob, ScrapingJob.id == ScrapingRun.job_id)
                .where(ScrapingJob.owner_id == actor.user.id)
                .order_by(ScrapingRun.created_at.desc(), ScrapingRun.id)
                .limit(8)
            )
        )
        .mappings()
        .all()
    )
    recent_jobs = await session.scalars(
        select(ScrapingJob)
        .where(ScrapingJob.owner_id == actor.user.id, ScrapingJob.archived_at.is_(None))
        .order_by(ScrapingJob.updated_at.desc(), ScrapingJob.id)
        .limit(6)
    )
    recoveries = await session.scalars(
        select(RecoveryAttempt)
        .where(RecoveryAttempt.job_id.in_(jobs))
        .order_by(RecoveryAttempt.created_at.desc(), RecoveryAttempt.id)
        .limit(6)
    )
    schedules = await session.scalars(
        select(Schedule)
        .where(
            Schedule.job_id.in_(jobs),
            Schedule.enabled.is_(True),
            Schedule.archived_at.is_(None),
            Schedule.next_run_at.is_not(None),
        )
        .order_by(Schedule.next_run_at, Schedule.id)
        .limit(6)
    )
    return Activity(
        runs=[RunActivity.model_validate(item) for item in runs],
        jobs=[JobActivity.model_validate(item) for item in recent_jobs],
        recoveries=[RecoveryActivity.model_validate(item) for item in recoveries],
        upcoming_schedules=[ScheduleResponse.model_validate(item) for item in schedules],
    )


@router.get("/execution-trends")
async def execution_trends(
    actor: CurrentActor, session: Session, days: Annotated[int, Query(ge=1, le=90)] = 14
) -> list[DailyExecutions]:
    first = utc_now().date() - timedelta(days=days - 1)
    starts_at = datetime.combine(first, time.min, tzinfo=UTC)
    day = func.date_trunc("day", func.timezone("UTC", ScrapingRun.created_at))
    rows = (
        await session.execute(
            select(day, ScrapingRun.status, func.count())
            .where(
                ScrapingRun.job_id.in_(owned_jobs(actor.user.id)),
                ScrapingRun.created_at >= starts_at,
            )
            .group_by(day, ScrapingRun.status)
        )
    ).all()
    result = {
        first + timedelta(days=offset): DailyExecutions(date=first + timedelta(days=offset))
        for offset in range(days)
    }
    for stamp, status, count in rows:
        series = result.get(stamp.date())
        if series is None:
            continue
        if status == RunStatus.SUCCEEDED:
            series.succeeded += count
        elif status == RunStatus.FAILED:
            series.failed += count
        else:
            series.other += count
    return list(result.values())
