"""Persisted record queries and bounded exports."""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from crawlmind.api.dependencies import get_session
from crawlmind.database.models import ScrapingJob, ScrapingRun
from crawlmind.jobs.errors import ResourceNotFoundError
from crawlmind.jobs.schemas import RecordPage, RecordResponse, SortOrder
from crawlmind.records.export import ExportLimitError, serialize_csv, serialize_json
from crawlmind.records.service import RecordService

router = APIRouter(tags=["records"])
Session = Annotated[AsyncSession, Depends(get_session)]


async def _page(
    session: AsyncSession,
    *,
    page: int,
    page_size: int,
    job_id: UUID | None,
    run_id: UUID | None,
    content_hash: str | None,
    seen_after: datetime | None,
    sort: str,
    order: str,
) -> RecordPage:
    items, total = await RecordService(session).list(
        page=page,
        page_size=page_size,
        job_id=job_id,
        run_id=run_id,
        content_hash=content_hash,
        seen_after=seen_after,
        sort=sort,
        order=order,
    )
    return RecordPage(
        items=[RecordResponse.model_validate(item) for item in items],
        page=page,
        page_size=page_size,
        total=total,
    )


@router.get("/records/export")
async def export_records(
    request: Request,
    session: Session,
    format: Literal["csv", "json"] = "json",
    job_id: UUID | None = None,
    run_id: UUID | None = None,
    content_hash: Annotated[str | None, Query(pattern=r"^[a-f0-9]{64}$")] = None,
    seen_after: datetime | None = None,
) -> Response:
    settings = request.app.state.settings
    if job_id is not None and await session.get(ScrapingJob, job_id) is None:
        raise ResourceNotFoundError("scraping job was not found")
    if run_id is not None and await session.get(ScrapingRun, run_id) is None:
        raise ResourceNotFoundError("scraping run was not found")
    records, total = await RecordService(session).list(
        page=1,
        page_size=settings.max_export_records,
        job_id=job_id,
        run_id=run_id,
        content_hash=content_hash,
        seen_after=seen_after,
        sort="first_seen_at",
        order="asc",
        limit_override=settings.max_export_records + 1,
    )
    if total > settings.max_export_records or len(records) > settings.max_export_records:
        raise ExportLimitError("export exceeds configured record limit")
    if format == "csv":
        body = serialize_csv(records, settings.max_export_bytes)
        media_type = "text/csv"
        filename = "crawlmind-records.csv"
    else:
        body = serialize_json(records, settings.max_export_bytes)
        media_type = "application/json"
        filename = "crawlmind-records.json"
    return Response(
        content=body,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/records", response_model=RecordPage)
async def list_records(
    session: Session,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=200)] = 50,
    job_id: UUID | None = None,
    run_id: UUID | None = None,
    content_hash: Annotated[str | None, Query(pattern=r"^[a-f0-9]{64}$")] = None,
    seen_after: datetime | None = None,
    sort: Literal["first_seen_at", "last_seen_at", "source_url"] = "last_seen_at",
    order: SortOrder = SortOrder.DESC,
) -> RecordPage:
    if job_id is not None and await session.get(ScrapingJob, job_id) is None:
        raise ResourceNotFoundError("scraping job was not found")
    if run_id is not None and await session.get(ScrapingRun, run_id) is None:
        raise ResourceNotFoundError("scraping run was not found")
    return await _page(
        session,
        page=page,
        page_size=page_size,
        job_id=job_id,
        run_id=run_id,
        content_hash=content_hash,
        seen_after=seen_after,
        sort=sort,
        order=order.value,
    )


@router.get("/records/{record_id}", response_model=RecordResponse)
async def get_record(record_id: UUID, session: Session) -> RecordResponse:
    return RecordResponse.model_validate(await RecordService(session).get(record_id))


@router.get("/jobs/{job_id}/records", response_model=RecordPage)
async def job_records(
    job_id: UUID,
    session: Session,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=200)] = 50,
    sort: Literal["first_seen_at", "last_seen_at", "source_url"] = "last_seen_at",
    order: SortOrder = SortOrder.DESC,
) -> RecordPage:
    if await session.get(ScrapingJob, job_id) is None:
        raise ResourceNotFoundError("scraping job was not found")
    return await _page(
        session,
        page=page,
        page_size=page_size,
        job_id=job_id,
        run_id=None,
        content_hash=None,
        seen_after=None,
        sort=sort,
        order=order.value,
    )


@router.get("/runs/{run_id}/records", response_model=RecordPage)
async def run_records(
    run_id: UUID,
    session: Session,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=200)] = 50,
    sort: Literal["first_seen_at", "last_seen_at", "source_url"] = "last_seen_at",
    order: SortOrder = SortOrder.DESC,
) -> RecordPage:
    if await session.get(ScrapingRun, run_id) is None:
        raise ResourceNotFoundError("scraping run was not found")
    return await _page(
        session,
        page=page,
        page_size=page_size,
        job_id=None,
        run_id=run_id,
        content_hash=None,
        seen_after=None,
        sort=sort,
        order=order.value,
    )
