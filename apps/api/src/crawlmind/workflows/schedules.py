"""Dispatch workflow cron occurrences from the existing maintenance task."""

from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from crawlmind.auth.ownership import owner_enabled
from crawlmind.auth.security import SecurityError
from crawlmind.config import Settings
from crawlmind.database.models import utc_now
from crawlmind.database.workflows import Workflow, WorkflowOccurrence
from crawlmind.jobs.errors import JobError
from crawlmind.scheduling.schemas import next_cron_time

from .graph import prepare
from .repository import admit, get_version, schedule_config
from .schemas import Graph


async def dispatch_due(sessions: async_sessionmaker[AsyncSession], settings: Settings) -> None:
    now = utc_now()
    async with sessions() as session:
        due = (
            await session.scalars(
                select(Workflow.id)
                .where(
                    Workflow.next_run_at <= now,
                    Workflow.enabled.is_(True),
                    Workflow.archived_at.is_(None),
                )
                .order_by(Workflow.next_run_at, Workflow.id)
                .limit(settings.max_schedule_occurrences_per_tick)
            )
        ).all()
    for workflow_id in due:
        async with sessions() as session, session.begin():
            workflow = await session.get(
                Workflow, workflow_id, with_for_update={"skip_locked": True}
            )
            if (
                workflow is None
                or not workflow.enabled
                or workflow.archived_at
                or workflow.next_run_at is None
                or workflow.next_run_at > now
            ):
                continue
            scheduled = workflow.next_run_at
            version = await get_version(session, workflow.id, workflow.current_version)
            try:
                config = schedule_config(prepare(Graph.model_validate(version.graph), settings))
            except JobError:
                config = None
            if (
                not config
                or not config.enabled
                or not await owner_enabled(session, workflow.owner_id)
            ):
                workflow.next_run_at = None
                continue
            earliest = scheduled + timedelta(seconds=settings.workflow_schedule_minimum_seconds - 1)
            workflow.next_run_at = next_cron_time(
                config.cron_expression,
                config.timezone,
                max(now, earliest),
            )
            occurrence = WorkflowOccurrence(
                workflow_id=workflow.id, scheduled_for=scheduled, status="created"
            )
            session.add(occurrence)
            late = now - scheduled > timedelta(seconds=config.misfire_grace_seconds)
            if late and config.misfire_policy == "skip":
                occurrence.status, occurrence.reason = "skipped", "misfire"
                continue
            try:
                async with session.begin_nested():
                    run = await admit(
                        session,
                        settings,
                        workflow,
                        trigger_type="scheduled",
                        idempotency_key=f"schedule:{scheduled.isoformat()}",
                    )
            except (JobError, SecurityError):
                occurrence.status, occurrence.reason = "skipped", "admission_blocked"
            else:
                occurrence.run_id = run.id
                occurrence.status = "coalesced" if late else "created"
