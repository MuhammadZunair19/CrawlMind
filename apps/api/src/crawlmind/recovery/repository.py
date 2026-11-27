"""Database helpers shared by run persistence and recovery workers."""

from datetime import timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from crawlmind.config import Settings
from crawlmind.database.models import (
    RECOVERY_ACTIVE,
    RecoveryAttempt,
    RecoveryEvent,
    ScrapingJob,
    ScrapingJobVersion,
    ScrapingRun,
    SelectorProfile,
    TaskOutbox,
    utc_now,
)
from crawlmind.jobs.errors import ResourceConflictError
from crawlmind.records.normalization import content_fingerprint
from crawlmind.recovery.schemas import Diagnostic, PageProfile, PolicyMode, RecoveryPolicy
from crawlmind.scraping.security import normalize_url

MAX_PROFILES = 8


class VerificationInProgress(ResourceConflictError):
    code = "verification_in_progress"


def page_key(url: str) -> str:
    return content_fingerprint({"url": normalize_url(url)})


async def profiles_for(
    session: AsyncSession, version: UUID, settings: Settings
) -> dict[str, PageProfile]:
    rows = await session.scalars(
        select(SelectorProfile)
        .where(
            SelectorProfile.job_version_id == version,
            SelectorProfile.updated_at
            >= utc_now() - timedelta(days=settings.recovery_profile_retention_days),
        )
        .order_by(SelectorProfile.updated_at.desc(), SelectorProfile.id)
        .limit(MAX_PROFILES)
    )
    return {row.page_key: PageProfile.model_validate(row.historical_profile) for row in rows}


async def write_profiles(
    session: AsyncSession, version: UUID, profiles: dict[str, PageProfile]
) -> None:
    for key, profile in list(profiles.items())[:MAX_PROFILES]:
        statement = insert(SelectorProfile).values(
            job_version_id=version,
            page_key=key,
            structural_fingerprint=profile.structure,
            historical_profile=profile.model_dump(mode="json"),
            sample_count=1,
        )
        await session.execute(
            statement.on_conflict_do_update(
                constraint="uq_selector_profile_version_page",
                set_={
                    "structural_fingerprint": statement.excluded.structural_fingerprint,
                    "historical_profile": statement.excluded.historical_profile,
                    "sample_count": SelectorProfile.sample_count + 1,
                    "updated_at": utc_now(),
                },
            )
        )


def emit(session: AsyncSession, attempt: RecoveryAttempt, kind: str, **metadata: Any) -> None:
    session.add(
        RecoveryEvent(recovery_attempt_id=attempt.id, event_type=kind, event_metadata=metadata)
    )


def enqueue(session: AsyncSession, attempt: RecoveryAttempt) -> None:
    session.add(
        TaskOutbox(
            recovery_attempt_id=attempt.id,
            event_type="execute_recovery_ai" if attempt.stage == "ai" else "execute_recovery",
            event_key=f"recovery:{attempt.id}:{attempt.generation}",
            payload={"attempt_id": str(attempt.id), "generation": attempt.generation},
            status="pending",
            available_at=utc_now(),
        )
    )


async def start_attempt(
    session: AsyncSession,
    run: ScrapingRun,
    policy: RecoveryPolicy,
    diagnostic: Diagnostic,
) -> RecoveryAttempt | None:
    if not diagnostic.eligible or policy.mode == PolicyMode.DISABLED:
        return None
    last = await session.scalar(
        select(RecoveryAttempt)
        .where(RecoveryAttempt.job_id == run.job_id)
        .order_by(RecoveryAttempt.created_at.desc())
        .limit(1)
    )
    if last and (
        last.status in RECOVERY_ACTIVE
        or last.updated_at > utc_now() - timedelta(seconds=policy.cooldown_seconds)
    ):
        return None
    attempt = await session.scalar(
        insert(RecoveryAttempt)
        .values(
            job_id=run.job_id,
            original_run_id=run.id,
            source_job_version_id=run.job_version_id,
            status="queued",
            stage="analysis",
            failure_category=diagnostic.category,
            diagnostic=diagnostic.model_dump(mode="json"),
            recovery_policy=policy.model_dump(mode="json"),
        )
        .on_conflict_do_nothing()
        .returning(RecoveryAttempt)
    )
    if attempt:
        emit(session, attempt, "queued", origin="structural_failure")
        enqueue(session, attempt)
    return attempt


async def guard_job_verification(session: AsyncSession, job_id: UUID) -> None:
    verifying = await session.scalar(
        select(RecoveryAttempt.id).where(
            RecoveryAttempt.job_id == job_id,
            RecoveryAttempt.status == "verifying",
        )
    )
    if verifying is not None:
        raise VerificationInProgress("the job has a recovery verification in progress")


def append_version(
    session: AsyncSession,
    job: ScrapingJob,
    configuration: dict[str, Any],
    schema: dict[str, Any],
    provenance: dict[str, Any],
) -> ScrapingJobVersion:
    version = ScrapingJobVersion(
        job_id=job.id,
        version_number=job.current_version + 1,
        configuration=configuration,
        extraction_schema=schema,
        configuration_hash=content_fingerprint(
            {"configuration": configuration, "extraction_schema": schema}
        ),
        recovery_provenance=provenance,
    )
    session.add(version)
    job.current_version = version.version_number
    job.target_url = str(configuration["target_url"])
    job.updated_at = utc_now()
    return version
