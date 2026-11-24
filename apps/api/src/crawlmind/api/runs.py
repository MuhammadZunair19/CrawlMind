"""Manual execution and run-history REST endpoints."""

from typing import Annotated, Literal, cast
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from crawlmind.api.dependencies import get_session
from crawlmind.database.core import DatabaseNotConfiguredError
from crawlmind.database.models import RunStatus, ScrapingJob
from crawlmind.jobs.errors import ResourceNotFoundError
from crawlmind.jobs.execution import ManualExecutionService, list_runs
from crawlmind.jobs.schemas import RunPage, RunResponse, SortOrder

router = APIRouter(tags=["runs"])
Session = Annotated[AsyncSession, Depends(get_session)]


class ReconcileRequest(BaseModel):
    older_than_seconds: int = Field(default=900, ge=60, le=86_400)


class ReconcileResponse(BaseModel):
    reconciled: int


def execution_service(request: Request) -> ManualExecutionService:
    execution = cast(ManualExecutionService | None, request.app.state.execution_service)
    if execution is None:
        raise DatabaseNotConfiguredError("database is not configured")
    return execution


@router.post("/jobs/{job_id}/run", response_model=RunResponse)
async def execute_job(job_id: UUID, request: Request) -> RunResponse:
    execution = execution_service(request)
    run = await execution.execute(job_id, request.headers.get("X-Correlation-ID", "manual-request"))
    return RunResponse.model_validate(run)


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
        items=[RunResponse.model_validate(item) for item in items],
        page=page,
        page_size=page_size,
        total=total,
    )


@router.get("/runs", response_model=RunPage)
async def all_runs(
    session: Session,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=200)] = 50,
    job_id: UUID | None = None,
    status: RunStatus | None = None,
    sort: Literal["created_at", "started_at", "status"] = "created_at",
    order: SortOrder = SortOrder.DESC,
) -> RunPage:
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
        items=[RunResponse.model_validate(item) for item in items],
        page=page,
        page_size=page_size,
        total=total,
    )


@router.post("/runs/reconcile-stale", response_model=ReconcileResponse)
async def reconcile_stale(payload: ReconcileRequest, request: Request) -> ReconcileResponse:
    count = await execution_service(request).reconcile_stale(payload.older_than_seconds)
    return ReconcileResponse(reconciled=count)


@router.get("/runs/{run_id}", response_model=RunResponse)
async def get_run(run_id: UUID, request: Request) -> RunResponse:
    run = await execution_service(request).get(run_id)
    if run is None:
        raise ResourceNotFoundError("scraping run was not found")
    return RunResponse.model_validate(run)
