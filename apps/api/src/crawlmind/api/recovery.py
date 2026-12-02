"""Trusted-local selector recovery policy, review and monitoring routes."""

from datetime import datetime, timedelta
from typing import Annotated, Any, Literal, cast
from uuid import UUID

from fastapi import APIRouter, Depends, Path, Query, Request
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import Integer, func, select
from sqlalchemy import cast as sql_cast
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from crawlmind.api.access import request_actor
from crawlmind.api.dependencies import get_session
from crawlmind.auth.ownership import owned_jobs
from crawlmind.config import Settings
from crawlmind.database.models import (
    RecoveryAttempt,
    RecoveryCandidate,
    RecoveryEvent,
    ScrapingJob,
    ScrapingJobVersion,
    ScrapingRun,
    utc_now,
)
from crawlmind.jobs.errors import JobConfigurationError, ResourceNotFoundError
from crawlmind.jobs.schemas import JobVersionResponse
from crawlmind.jobs.service import JobService, validate_recovery_policy
from crawlmind.recovery.schemas import Diagnostic, PolicyMode, RecoveryPolicy, SelectorPlan
from crawlmind.recovery.service import RecoveryService

router = APIRouter(tags=["selector recovery"])
Session = Annotated[AsyncSession, Depends(get_session)]


class PolicyPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mode: PolicyMode | None = None
    allow_ai: bool | None = None
    auto_rollback: bool | None = None
    minimum_score: float | None = None
    minimum_samples: int | None = None
    maximum_attempts: int | None = None
    maximum_changed_fields: int | None = None
    cooldown_seconds: int | None = None


class RecoveryView(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    job_id: UUID
    original_run_id: UUID
    source_job_version_id: UUID
    selected_candidate_id: UUID | None
    promoted_job_version_id: UUID | None
    verification_run_id: UUID | None
    rollback_job_version_id: UUID | None
    status: str
    stage: str
    failure_category: str
    diagnostic: Diagnostic
    recovery_policy: RecoveryPolicy
    summary: dict[str, Any] | None
    approval_kind: str | None
    error_code: str | None
    confidence_score: float | None
    ai_assistance_used: bool
    execution_count: int
    retry_count: int
    generation: int
    created_at: datetime
    started_at: datetime | None
    completed_at: datetime | None


class RecoveryPage(BaseModel):
    items: list[RecoveryView]
    offset: int
    limit: int


class StatusLink(BaseModel):
    attempt_id: UUID
    status: str
    status_url: str

    @classmethod
    def from_attempt(cls, attempt: RecoveryAttempt) -> "StatusLink":
        return cls(
            attempt_id=attempt.id,
            status=attempt.status,
            status_url=f"/api/v1/recovery-attempts/{attempt.id}",
        )


class CandidateView(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    generation: int
    generation_method: str
    plan: SelectorPlan
    validation_score: float
    score_breakdown: dict[str, float]
    evidence_summary: dict[str, Any]
    created_at: datetime


class EventView(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    event_type: str
    event_metadata: dict[str, Any]
    created_at: datetime


class Approval(BaseModel):
    model_config = ConfigDict(extra="forbid")
    candidate_id: UUID


class RestoreRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_current_version: int | None = Field(default=None, ge=1)


class RecoveryMetrics(BaseModel):
    days: int
    statuses: dict[str, int]
    eligible_failures: int
    ineligible_failures: int
    promotions: int
    ai_assisted_attempts: int
    deterministic_recoveries: int
    ai_assisted_recoveries: int
    unsuccessful_verifications: int
    validated_candidates: int
    rejected_candidates: int
    mean_ai_ms: float | None
    mean_terminal_seconds: float | None
    mean_seconds_to_recovery: float | None
    terminal_success_rate: float | None


def _service(request: Request) -> RecoveryService:
    return RecoveryService(
        cast(
            async_sessionmaker[AsyncSession], request.app.state.database.require_session_factory()
        ),
        request.app.state.settings,
    )


async def _job(session: AsyncSession, job_id: UUID, *, lock: bool = False) -> ScrapingJob:
    job = await session.get(ScrapingJob, job_id, with_for_update=lock)
    if job is None or job.archived_at is not None:
        raise ResourceNotFoundError("active scraping job was not found")
    return job


@router.get("/jobs/{job_id}/recovery-policy")
async def get_policy(job_id: UUID, session: Session) -> RecoveryPolicy:
    return RecoveryPolicy.model_validate((await _job(session, job_id)).recovery_policy or {})


@router.patch("/jobs/{job_id}/recovery-policy")
async def patch_policy(
    job_id: UUID, patch: PolicyPatch, request: Request, session: Session
) -> RecoveryPolicy:
    job = await _job(session, job_id, lock=True)
    changes = patch.model_dump(exclude_unset=True)
    if not job.recovery_policy and changes and "mode" not in changes:
        changes["mode"] = PolicyMode.SUGGEST_ONLY
    try:
        policy = RecoveryPolicy.model_validate({**(job.recovery_policy or {}), **changes})
    except ValidationError as exc:
        raise JobConfigurationError("invalid recovery policy settings") from exc
    if policy.mode != PolicyMode.DISABLED:
        settings: Settings = request.app.state.settings
        current = await session.scalar(
            select(ScrapingJobVersion).where(
                ScrapingJobVersion.job_id == job_id,
                ScrapingJobVersion.version_number == job.current_version,
            )
        )
        if current is None:
            raise JobConfigurationError("job configuration version is missing")
        validate_recovery_policy(
            settings,
            policy,
            current.configuration.get("extraction_strategy", "deterministic"),
            len(current.extraction_schema.get("fields", [])),
        )
    job.recovery_policy = policy.model_dump(mode="json")
    job.updated_at = utc_now()
    await session.commit()
    return policy


@router.post("/runs/{run_id}/recover", status_code=202)
async def recover(run_id: UUID, request: Request) -> StatusLink:
    return StatusLink.from_attempt(await _service(request).submit(run_id))


@router.get("/recovery-attempts")
async def list_attempts(
    request: Request,
    session: Session,
    job_id: UUID | None = None,
    original_run_id: UUID | None = None,
    status: Literal[
        "queued",
        "analyzing",
        "ai_queued",
        "awaiting_approval",
        "approval_queued",
        "verifying",
        "recovered",
        "rolled_back",
        "failed",
        "rejected",
        "cancelled",
    ]
    | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0, le=100000)] = 0,
) -> RecoveryPage:
    query = select(RecoveryAttempt).where(
        RecoveryAttempt.job_id.in_(owned_jobs(request_actor(request).user.id))
    )
    if job_id is not None:
        query = query.where(RecoveryAttempt.job_id == job_id)
    if original_run_id is not None:
        query = query.where(RecoveryAttempt.original_run_id == original_run_id)
    if status is not None:
        query = query.where(RecoveryAttempt.status == status)
    rows = await session.scalars(
        query.order_by(RecoveryAttempt.created_at.desc(), RecoveryAttempt.id)
        .offset(offset)
        .limit(limit)
    )
    return RecoveryPage(
        items=[RecoveryView.model_validate(row) for row in rows], offset=offset, limit=limit
    )


async def _attempt(session: AsyncSession, attempt_id: UUID) -> RecoveryAttempt:
    row = await session.get(RecoveryAttempt, attempt_id)
    if row is None:
        raise ResourceNotFoundError("recovery attempt was not found")
    return row


@router.get("/recovery-attempts/{attempt_id}")
async def attempt_status(attempt_id: UUID, session: Session) -> RecoveryView:
    return RecoveryView.model_validate(await _attempt(session, attempt_id))


@router.get("/recovery-attempts/{attempt_id}/candidates")
async def list_candidates(
    attempt_id: UUID,
    session: Session,
    limit: Annotated[int, Query(ge=1, le=100)] = 12,
    offset: Annotated[int, Query(ge=0, le=1000)] = 0,
) -> list[CandidateView]:
    await _attempt(session, attempt_id)
    rows = await session.scalars(
        select(RecoveryCandidate)
        .where(RecoveryCandidate.recovery_attempt_id == attempt_id)
        .order_by(
            RecoveryCandidate.generation.desc(),
            RecoveryCandidate.validation_score.desc(),
            RecoveryCandidate.id,
        )
        .offset(offset)
        .limit(limit)
    )
    return [CandidateView.model_validate(row) for row in rows]


@router.get("/recovery-attempts/{attempt_id}/events")
async def list_events(
    attempt_id: UUID,
    session: Session,
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
    offset: Annotated[int, Query(ge=0, le=1000)] = 0,
) -> list[EventView]:
    await _attempt(session, attempt_id)
    rows = await session.scalars(
        select(RecoveryEvent)
        .where(RecoveryEvent.recovery_attempt_id == attempt_id)
        .order_by(RecoveryEvent.created_at.desc(), RecoveryEvent.id)
        .offset(offset)
        .limit(limit)
    )
    return [EventView.model_validate(row) for row in rows]


@router.post("/recovery-attempts/{attempt_id}/approve", status_code=202)
async def approve(attempt_id: UUID, body: Approval, request: Request) -> StatusLink:
    return StatusLink.from_attempt(await _service(request).approve(attempt_id, body.candidate_id))


@router.post("/recovery-attempts/{attempt_id}/reject")
async def reject(attempt_id: UUID, request: Request) -> RecoveryView:
    return RecoveryView.model_validate(await _service(request).act(attempt_id, "reject"))


@router.post("/recovery-attempts/{attempt_id}/cancel")
async def cancel(attempt_id: UUID, request: Request) -> RecoveryView:
    return RecoveryView.model_validate(await _service(request).act(attempt_id, "cancel"))


@router.post("/recovery-attempts/{attempt_id}/retry", status_code=202)
async def retry(attempt_id: UUID, request: Request) -> StatusLink:
    return StatusLink.from_attempt(await _service(request).act(attempt_id, "retry"))


@router.post("/jobs/{job_id}/versions/{version}/restore")
async def restore(
    job_id: UUID,
    version: Annotated[int, Path(ge=1)],
    request: Request,
    session: Session,
    body: RestoreRequest | None = None,
) -> JobVersionResponse:
    service = JobService(session, request.app.state.settings, request.app.state.url_policy)
    return JobVersionResponse.model_validate(
        await service.restore_version(
            job_id, version, body.expected_current_version if body else None
        )
    )


@router.get("/recovery/metrics")
async def metrics(
    request: Request, session: Session, days: Annotated[int, Query(ge=1, le=90)] = 7
) -> RecoveryMetrics:
    since = utc_now() - timedelta(days=days)
    jobs = owned_jobs(request_actor(request).user.id)
    attempts = RecoveryAttempt.job_id.in_(jobs)
    counts = {
        status: count
        for status, count in (
            await session.execute(
                select(
                    RecoveryAttempt.status,
                    func.count(),
                )
                .where(attempts, RecoveryAttempt.created_at >= since)
                .group_by(RecoveryAttempt.status)
            )
        ).all()
    }
    eligible = ScrapingRun.recovery_diagnostic["eligible"].as_boolean()
    detected = (
        await session.execute(
            select(
                func.count().filter(eligible.is_(True)),
                func.count().filter(eligible.is_(False)),
            ).where(
                ScrapingRun.finished_at >= since,
                ScrapingRun.job_id.in_(jobs),
                ScrapingRun.status.in_(("failed", "partially_succeeded")),
            )
        )
    ).one()
    elapsed = func.extract("epoch", RecoveryAttempt.completed_at - RecoveryAttempt.created_at)
    recovered = RecoveryAttempt.status == "recovered"
    (
        promotions,
        ai_assisted_attempts,
        unsuccessful_verifications,
        rejected_candidates,
        mean_ai_ms,
        mean_seconds_to_recovery,
        mean_terminal_seconds,
        deterministic_recoveries,
        ai_assisted_recoveries,
    ) = (
        await session.execute(
            select(
                func.count().filter(RecoveryAttempt.promoted_job_version_id.is_not(None)),
                func.count().filter(RecoveryAttempt.ai_assistance_used.is_(True)),
                func.count().filter(
                    RecoveryAttempt.verification_run_id.is_not(None),
                    RecoveryAttempt.status.in_(("failed", "rolled_back")),
                ),
                func.sum(
                    sql_cast(RecoveryAttempt.summary["rejected_candidates"].as_string(), Integer)
                ),
                func.avg(sql_cast(RecoveryAttempt.summary["ai_ms"].as_string(), Integer)),
                func.avg(elapsed).filter(recovered),
                func.avg(elapsed),
                func.count().filter(
                    recovered, RecoveryCandidate.generation_method == "deterministic"
                ),
                func.count().filter(recovered, RecoveryCandidate.generation_method == "ai"),
            )
            .select_from(RecoveryAttempt)
            .outerjoin(
                RecoveryCandidate, RecoveryCandidate.id == RecoveryAttempt.selected_candidate_id
            )
            .where(attempts, RecoveryAttempt.created_at >= since)
        )
    ).one()
    validated_candidates = await session.scalar(
        select(func.count())
        .select_from(RecoveryCandidate)
        .where(
            RecoveryCandidate.created_at >= since,
            RecoveryCandidate.recovery_attempt_id.in_(select(RecoveryAttempt.id).where(attempts)),
        )
    )
    terminal = sum(
        counts.get(status, 0)
        for status in ("recovered", "failed", "rejected", "cancelled", "rolled_back")
    )
    return RecoveryMetrics(
        days=days,
        statuses=counts,
        eligible_failures=detected[0],
        ineligible_failures=detected[1],
        promotions=promotions,
        ai_assisted_attempts=ai_assisted_attempts,
        deterministic_recoveries=deterministic_recoveries,
        ai_assisted_recoveries=ai_assisted_recoveries,
        unsuccessful_verifications=unsuccessful_verifications,
        validated_candidates=validated_candidates or 0,
        rejected_candidates=rejected_candidates or 0,
        mean_ai_ms=mean_ai_ms,
        mean_terminal_seconds=mean_terminal_seconds,
        mean_seconds_to_recovery=mean_seconds_to_recovery,
        terminal_success_rate=counts.get("recovered", 0) / terminal if terminal else None,
    )
