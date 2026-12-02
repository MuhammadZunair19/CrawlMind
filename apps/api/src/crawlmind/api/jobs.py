"""Scraping job and immutable-version REST endpoints."""

from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Path, Query, Request, Response, status
from sqlalchemy import func, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from crawlmind.api.access import request_actor
from crawlmind.api.dependencies import get_session
from crawlmind.database.models import ExtractedRecord, ScrapingJob, ScrapingJobVersion, ScrapingRun
from crawlmind.jobs.schemas import (
    JobCreate,
    JobPage,
    JobPatch,
    JobResponse,
    JobVersionResponse,
    SortOrder,
)
from crawlmind.jobs.service import JobService

router = APIRouter(prefix="/jobs", tags=["jobs"])
Session = Annotated[AsyncSession, Depends(get_session)]


def service(request: Request, session: AsyncSession) -> JobService:
    return JobService(session, request.app.state.settings, request.app.state.url_policy)


async def summarize_jobs(session: AsyncSession, jobs: list[ScrapingJob]) -> list[JobResponse]:
    if not jobs:
        return []
    ids = [job.id for job in jobs]
    recent = {
        run.job_id: run
        for run in await session.scalars(
            select(ScrapingRun)
            .where(ScrapingRun.job_id.in_(ids))
            .distinct(ScrapingRun.job_id)
            .order_by(ScrapingRun.job_id, ScrapingRun.created_at.desc(), ScrapingRun.id)
        )
    }
    counts = dict(
        (job_id, count)
        for job_id, count in (
            await session.execute(
                select(ExtractedRecord.job_id, func.count())
                .where(ExtractedRecord.job_id.in_(ids))
                .group_by(ExtractedRecord.job_id)
            )
        ).all()
    )
    versions = {
        version.job_id: version.configuration
        for version in await session.scalars(
            select(ScrapingJobVersion).where(
                tuple_(ScrapingJobVersion.job_id, ScrapingJobVersion.version_number).in_(
                    [(job.id, job.current_version) for job in jobs]
                )
            )
        )
    }
    response = []
    for job in jobs:
        latest = recent.get(job.id)
        config = versions.get(job.id, {})
        response.append(
            JobResponse.model_validate(job).model_copy(
                update={
                    "latest_run_id": latest.id if latest else None,
                    "latest_run_status": latest.status if latest else None,
                    "last_execution_at": latest.started_at if latest else None,
                    "record_count": counts.get(job.id, 0),
                    "recovery_mode": (job.recovery_policy or {}).get("mode", "disabled"),
                    "render_mode": config.get("render_mode", "auto"),
                    "extraction_strategy": config.get("extraction_strategy", "deterministic"),
                }
            )
        )
    return response


@router.post("", response_model=JobResponse, status_code=status.HTTP_201_CREATED)
async def create_job(payload: JobCreate, request: Request, session: Session) -> JobResponse:
    job = await service(request, session).create(payload, owner_id=request_actor(request).user.id)
    request.state.audit_resource_id = job.id
    return JobResponse.model_validate(job)


@router.get("", response_model=JobPage)
async def list_jobs(
    request: Request,
    session: Session,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=200)] = 50,
    enabled: bool | None = None,
    archived: bool | None = False,
    sort: Literal["created_at", "updated_at", "name"] = "created_at",
    order: SortOrder = SortOrder.DESC,
    search: Annotated[str | None, Query(max_length=100)] = None,
) -> JobPage:
    items, total = await service(request, session).list(
        page=page,
        page_size=page_size,
        enabled=enabled,
        archived=archived,
        sort=sort,
        order=order.value,
        owner_id=request_actor(request).user.id,
        search=search,
    )
    return JobPage(
        items=await summarize_jobs(session, items),
        page=page,
        page_size=page_size,
        total=total,
    )


@router.get("/{job_id}", response_model=JobResponse)
async def get_job(job_id: UUID, request: Request, session: Session) -> JobResponse:
    job = await service(request, session).get(job_id)
    return (await summarize_jobs(session, [job]))[0]


@router.patch("/{job_id}", response_model=JobResponse)
async def update_job(
    job_id: UUID, payload: JobPatch, request: Request, session: Session
) -> JobResponse:
    return JobResponse.model_validate(await service(request, session).update(job_id, payload))


@router.delete("/{job_id}", status_code=status.HTTP_204_NO_CONTENT)
async def archive_job(job_id: UUID, request: Request, session: Session) -> Response:
    await service(request, session).archive(job_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/{job_id}/versions", response_model=list[JobVersionResponse])
async def list_versions(
    job_id: UUID, request: Request, session: Session
) -> list[JobVersionResponse]:
    versions = await service(request, session).versions(job_id)
    return [JobVersionResponse.model_validate(version) for version in versions]


@router.get("/{job_id}/versions/{version}", response_model=JobVersionResponse)
async def get_version(
    job_id: UUID, version: Annotated[int, Path(ge=1)], request: Request, session: Session
) -> JobVersionResponse:
    return JobVersionResponse.model_validate(
        await service(request, session).version(job_id, version)
    )
