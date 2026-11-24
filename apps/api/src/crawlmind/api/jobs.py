"""Scraping job and immutable-version REST endpoints."""

from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Path, Query, Request, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from crawlmind.api.dependencies import get_session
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


@router.post("", response_model=JobResponse, status_code=status.HTTP_201_CREATED)
async def create_job(payload: JobCreate, request: Request, session: Session) -> JobResponse:
    return JobResponse.model_validate(await service(request, session).create(payload))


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
) -> JobPage:
    items, total = await service(request, session).list(
        page=page,
        page_size=page_size,
        enabled=enabled,
        archived=archived,
        sort=sort,
        order=order.value,
    )
    return JobPage(
        items=[JobResponse.model_validate(item) for item in items],
        page=page,
        page_size=page_size,
        total=total,
    )


@router.get("/{job_id}", response_model=JobResponse)
async def get_job(job_id: UUID, request: Request, session: Session) -> JobResponse:
    return JobResponse.model_validate(await service(request, session).get(job_id))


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
