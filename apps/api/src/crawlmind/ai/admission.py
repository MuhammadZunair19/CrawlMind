"""Bound queued and running work across the dedicated AI consumers."""

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from crawlmind.ai.provider import AIError
from crawlmind.config import Settings
from crawlmind.database.models import AIOperation, ScrapingJobVersion, ScrapingRun


async def admit_ai(session: AsyncSession, settings: Settings) -> None:
    available = await session.scalar(text("SELECT pg_try_advisory_xact_lock(47102810490)"))
    if not available:
        raise AIError("ai_queue_busy", "AI queue admission is busy; retry the submission")
    operations = await session.scalar(
        select(func.count())
        .select_from(AIOperation)
        .where(
            AIOperation.status.in_(("queued", "running")),
            AIOperation.run_id.is_(None),
        )
    )
    runs = await session.scalar(
        select(func.count())
        .select_from(ScrapingRun)
        .join(ScrapingJobVersion, ScrapingRun.job_version_id == ScrapingJobVersion.id)
        .where(
            ScrapingRun.status.in_(("pending", "queued", "running", "retrying")),
            ScrapingJobVersion.configuration["extraction_strategy"]
            .as_string()
            .in_(("ai", "hybrid")),
        )
    )
    if (operations or 0) + (runs or 0) >= settings.ai_max_pending:
        raise AIError("ai_queue_full", "AI operation backlog has reached its limit")


async def admit_job_ai(
    session: AsyncSession, version: ScrapingJobVersion, settings: Settings
) -> None:
    strategy = version.configuration.get("extraction_strategy")
    if strategy in {"ai", "hybrid"}:
        if not settings.ai_enabled and not (
            strategy == "hybrid" and version.configuration.get("ai_allow_fallback")
        ):
            raise AIError("ai_disabled", "Local AI is disabled")
        await admit_ai(session, settings)
