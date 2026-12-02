"""Application-managed dead-letter registry and safe replay."""

from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from crawlmind.ai.admission import admit_job_ai
from crawlmind.auth.ownership import admit_run, owned_runs
from crawlmind.config import Settings
from crawlmind.database.models import (
    DeadLetterTask,
    RunStatus,
    ScrapingJob,
    ScrapingJobVersion,
    ScrapingRun,
    TriggerType,
    utc_now,
)
from crawlmind.execution.coordinator import add_execution_event, submission_fingerprint
from crawlmind.jobs.errors import ResourceConflictError, ResourceNotFoundError
from crawlmind.recovery.repository import guard_job_verification
from crawlmind.scraping.security import UrlSafetyPolicy


class DeadLetterService:
    def __init__(
        self, session: AsyncSession, settings: Settings, url_policy: UrlSafetyPolicy
    ) -> None:
        self._session = session
        self._settings = settings
        self._policy = url_policy

    async def get(self, dead_letter_id: UUID) -> DeadLetterTask:
        item = await self._session.get(DeadLetterTask, dead_letter_id)
        if item is None:
            raise ResourceNotFoundError("dead-letter record was not found")
        return item

    async def list(
        self,
        page: int,
        page_size: int,
        status: str | None,
        *,
        owner_id: UUID | None = None,
        search: str | None = None,
    ) -> tuple[list[DeadLetterTask], int]:
        conditions = [] if status is None else [DeadLetterTask.status == status]
        if owner_id is not None:
            conditions.append(DeadLetterTask.run_id.in_(owned_runs(owner_id)))
        if search:
            conditions.append(
                DeadLetterTask.error_code.icontains(search, autoescape=True)
                | DeadLetterTask.failure_category.icontains(search, autoescape=True)
            )
        statement = (
            select(DeadLetterTask)
            .where(*conditions)
            .order_by(DeadLetterTask.created_at.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        total = await self._session.scalar(
            select(func.count()).select_from(DeadLetterTask).where(*conditions)
        )
        return list((await self._session.scalars(statement)).all()), int(total or 0)

    async def resolve(self, dead_letter_id: UUID) -> DeadLetterTask:
        item = await self.get(dead_letter_id)
        if item.status == "open":
            item.status = "resolved"
            item.resolved_at = utc_now()
            await self._session.commit()
            await self._session.refresh(item)
        return item

    async def replay(self, dead_letter_id: UUID) -> ScrapingRun:
        item = await self._session.scalar(
            select(DeadLetterTask).where(DeadLetterTask.id == dead_letter_id).with_for_update()
        )
        if item is None:
            raise ResourceNotFoundError("dead-letter record was not found")
        if item.status != "open" or item.replay_run_id is not None:
            raise ResourceConflictError("dead-letter record was already resolved or replayed")
        original = await self._session.get(ScrapingRun, item.run_id)
        if original is None:
            raise ResourceConflictError("original failed run is missing")
        job = await self._session.get(ScrapingJob, original.job_id, with_for_update=True)
        version = await self._session.get(ScrapingJobVersion, original.job_version_id)
        if job is None or version is None:
            raise ResourceConflictError("original job configuration is missing")
        if job.archived_at is not None or not job.enabled:
            raise ResourceConflictError("scraping job is disabled or archived")
        await guard_job_verification(self._session, job.id)
        if not await admit_run(self._session, job, self._settings):
            raise ResourceConflictError("account cannot admit another execution")
        await self._policy.validate(str(version.configuration["target_url"]))
        await admit_job_ai(self._session, version, self._settings)
        run = ScrapingRun(
            job_id=job.id,
            job_version_id=version.id,
            status=RunStatus.PENDING.value,
            trigger_type=TriggerType.REPLAY.value,
            correlation_id=f"dead-letter-replay:{item.id}"[:100],
            submission_fingerprint=submission_fingerprint(
                job.id, version.id, TriggerType.REPLAY.value
            ),
            maximum_attempts=self._settings.maximum_execution_attempts,
        )
        self._session.add(run)
        await self._session.flush()
        add_execution_event(self._session, run)
        item.status = "replayed"
        item.replay_run_id = run.id
        item.resolved_at = utc_now()
        try:
            await self._session.commit()
        except IntegrityError as exc:
            await self._session.rollback()
            raise ResourceConflictError("scraping job already has an active execution") from exc
        await self._session.refresh(run)
        return run
