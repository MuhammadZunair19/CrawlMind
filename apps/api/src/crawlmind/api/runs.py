"""Manual execution and run-history REST endpoints."""

from datetime import datetime
from typing import Annotated, Literal, cast
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Request, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from crawlmind.api.access import Administrator, request_actor
from crawlmind.api.dependencies import get_session
from crawlmind.database.core import DatabaseNotConfiguredError
from crawlmind.database.models import (
    ExecutionAttempt,
    RunStatus,
    ScrapingJob,
    ScrapingJobVersion,
    ScrapingRun,
    TriggerType,
)
from crawlmind.execution.coordinator import ExecutionCoordinator
from crawlmind.execution.recovery import reconcile_expired_leases
from crawlmind.jobs.errors import JobConfigurationError, ResourceNotFoundError
from crawlmind.jobs.execution import ManualExecutionService, list_runs
from crawlmind.jobs.schemas import RunPage, RunResponse, SortOrder
from crawlmind.logging import correlation_id

router = APIRouter(tags=["runs"])
Session = Annotated[AsyncSession, Depends(get_session)]


class ReconcileRequest(BaseModel):
    older_than_seconds: int = Field(default=900, ge=60, le=86_400)


class ReconcileResponse(BaseModel):
    reconciled: int


class EnqueueResponse(BaseModel):
    run_id: UUID
    job_id: UUID
    configuration_version: int
    status: str
    created_at: datetime
    status_url: str


class AttemptResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    run_id: UUID
    attempt_number: int
    task_id: str | None
    worker_id: str | None
    status: str
    started_at: datetime
    finished_at: datetime | None
    heartbeat_at: datetime
    lease_expires_at: datetime
    fencing_token: int
    error_code: str | None
    error_message: str | None
    retryable: bool | None
    duration_ms: int | None
    created_at: datetime


def execution_service(request: Request) -> ManualExecutionService:
    execution = cast(ManualExecutionService | None, request.app.state.execution_service)
    if execution is None:
        raise DatabaseNotConfiguredError("database is not configured")
    return execution


async def summarize_runs(session: AsyncSession, runs: list[ScrapingRun]) -> list[RunResponse]:
    versions = (
        dict(
            (version_id, number)
            for version_id, number in (
                await session.execute(
                    select(ScrapingJobVersion.id, ScrapingJobVersion.version_number).where(
                        ScrapingJobVersion.id.in_({run.job_version_id for run in runs})
                    )
                )
            ).all()
        )
        if runs
        else {}
    )
    return [
        RunResponse.model_validate(run).model_copy(
            update={"configuration_version": versions.get(run.job_version_id)}
        )
        for run in runs
    ]


@router.post("/jobs/{job_id}/run", response_model=RunResponse)
async def execute_job(job_id: UUID, request: Request) -> RunResponse:
    execution = execution_service(request)
    run = await execution.execute(job_id, correlation_id.get() or "manual-request")
    return RunResponse.model_validate(run)


@router.post(
    "/jobs/{job_id}/enqueue",
    response_model=EnqueueResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def enqueue_job(
    job_id: UUID,
    request: Request,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key", max_length=200)] = None,
) -> EnqueueResponse:
    coordinator = ExecutionCoordinator(
        request.app.state.database.require_session_factory(), request.app.state.settings
    )
    try:
        run, _created = await coordinator.submit(
            job_id,
            correlation_id=correlation_id.get() or "async-request",
            idempotency_key=idempotency_key,
        )
    except ValueError as exc:
        raise JobConfigurationError(str(exc)) from exc
    async with request.app.state.database.require_session_factory()() as session:
        job_version = await session.get(ScrapingJobVersion, run.job_version_id)
        version = job_version.version_number if job_version is not None else 0
    return EnqueueResponse(
        run_id=run.id,
        job_id=run.job_id,
        configuration_version=version,
        status=run.status,
        created_at=run.created_at,
        status_url=f"/api/v1/runs/{run.id}",
    )


@router.get("/jobs/{job_id}/runs", response_model=RunPage)
async def job_runs(
    job_id: UUID,
    session: Session,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=200)] = 50,
    status: RunStatus | None = None,
    sort: Literal["created_at", "started_at", "status"] = "created_at",
    order: SortOrder = SortOrder.DESC,
) -> RunPage:
    if await session.get(ScrapingJob, job_id) is None:
        raise ResourceNotFoundError("scraping job was not found")
    items, total = await list_runs(
        session,
        page=page,
        page_size=page_size,
        job_id=job_id,
        status=status.value if status else None,
        sort=sort,
        order=order.value,
    )
    return RunPage(
        items=await summarize_runs(session, items),
        page=page,
        page_size=page_size,
        total=total,
    )


@router.get("/runs", response_model=RunPage)
async def all_runs(
    request: Request,
    session: Session,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=200)] = 50,
    job_id: UUID | None = None,
    status: RunStatus | None = None,
    sort: Literal["created_at", "started_at", "status"] = "created_at",
    order: SortOrder = SortOrder.DESC,
    trigger_type: TriggerType | None = None,
    created_after: datetime | None = None,
    created_before: datetime | None = None,
    version_number: Annotated[int | None, Query(ge=1, le=1_000_000_000)] = None,
) -> RunPage:
    items, total = await list_runs(
        session,
        page=page,
        page_size=page_size,
        job_id=job_id,
        owner_id=request_actor(request).user.id,
        trigger_type=trigger_type,
        created_after=created_after,
        created_before=created_before,
        version_number=version_number,
        status=status.value if status else None,
        sort=sort,
        order=order.value,
    )
    return RunPage(
        items=await summarize_runs(session, items),
        page=page,
        page_size=page_size,
        total=total,
    )


@router.post("/runs/reconcile-stale", response_model=ReconcileResponse)
async def reconcile_stale(
    payload: ReconcileRequest, request: Request, _actor: Administrator
) -> ReconcileResponse:
    count = await reconcile_expired_leases(
        request.app.state.database.require_session_factory(), request.app.state.settings
    )
    count += await execution_service(request).reconcile_stale(payload.older_than_seconds)
    return ReconcileResponse(reconciled=count)


@router.post("/runs/{run_id}/cancel", response_model=RunResponse)
async def cancel_run(run_id: UUID, request: Request) -> RunResponse:
    run = await ExecutionCoordinator(
        request.app.state.database.require_session_factory(), request.app.state.settings
    ).request_cancellation(run_id)
    return RunResponse.model_validate(run)


@router.get("/runs/{run_id}/attempts", response_model=list[AttemptResponse])
async def run_attempts(run_id: UUID, request: Request, session: Session) -> list[AttemptResponse]:
    if await session.get(ScrapingRun, run_id) is None:
        raise ResourceNotFoundError("scraping run was not found")
    items = list(
        (
            await session.scalars(
                select(ExecutionAttempt)
                .where(ExecutionAttempt.run_id == run_id)
                .order_by(ExecutionAttempt.attempt_number)
            )
        ).all()
    )
    private = (
        {"task_id": None, "worker_id": None} if request_actor(request).user.role != "admin" else {}
    )
    return [AttemptResponse.model_validate(item).model_copy(update=private) for item in items]


@router.get("/runs/{run_id}", response_model=RunResponse)
async def get_run(run_id: UUID, request: Request, session: Session) -> RunResponse:
    run = await execution_service(request).get(run_id)
    if run is None:
        raise ResourceNotFoundError("scraping run was not found")
    return (await summarize_runs(session, [run]))[0]
