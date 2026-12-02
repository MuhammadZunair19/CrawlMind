"""SQL ownership predicates used by the API and internal admissions."""

from uuid import UUID

from sqlalchemy import Select, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from crawlmind.config import Settings
from crawlmind.database.accounts import UserAccount
from crawlmind.database.models import AIOperation, RunStatus, ScrapingJob, ScrapingRun
from crawlmind.jobs.errors import ResourceNotFoundError

from .security import SecurityError

ACTIVE_RUNS = (RunStatus.PENDING, RunStatus.QUEUED, RunStatus.RUNNING, RunStatus.RETRYING)


def owned_jobs(owner_id: UUID) -> Select[tuple[UUID]]:
    return select(ScrapingJob.id).where(ScrapingJob.owner_id == owner_id)


def owned_runs(owner_id: UUID) -> Select[tuple[UUID]]:
    return select(ScrapingRun.id).where(ScrapingRun.job_id.in_(owned_jobs(owner_id)))


def owns_operation(owner_id: UUID) -> ColumnElement[bool]:
    return or_(
        (AIOperation.job_id.is_(None)) & (AIOperation.owner_id == owner_id),
        AIOperation.job_id.in_(owned_jobs(owner_id)),
    )


async def assert_owner(session: AsyncSession, statement: Select[tuple[UUID]]) -> None:
    if await session.scalar(statement) is None:
        raise ResourceNotFoundError("resource was not found")


async def lock_active_owner(session: AsyncSession, owner_id: UUID) -> None:
    active = await session.scalar(
        select(UserAccount.is_active).where(UserAccount.id == owner_id).with_for_update()
    )
    if not active:
        raise SecurityError(403, "account_disabled", "Account is unavailable")


async def owner_enabled(session: AsyncSession, owner_id: UUID | None) -> bool:
    return owner_id is None or bool(
        await session.scalar(select(UserAccount.is_active).where(UserAccount.id == owner_id))
    )


async def admit_run(session: AsyncSession, job: ScrapingJob, settings: Settings) -> bool:
    """Call while holding the job row lock, then reserve capacity in the same transaction."""
    if job.owner_id is None:
        return True
    active = await session.scalar(
        select(UserAccount.is_active).where(UserAccount.id == job.owner_id).with_for_update()
    )
    if not active:
        return False
    count = await session.scalar(
        select(func.count())
        .select_from(ScrapingRun)
        .where(
            ScrapingRun.job_id.in_(owned_jobs(job.owner_id)), ScrapingRun.status.in_(ACTIVE_RUNS)
        )
    )
    return int(count or 0) < settings.max_active_runs_per_user
