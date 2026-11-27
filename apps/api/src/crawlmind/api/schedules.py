"""Recurring schedule REST API."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from crawlmind.api.dependencies import get_session
from crawlmind.scheduling.schemas import (
    OccurrencePage,
    OccurrenceResponse,
    ScheduleCreate,
    SchedulePage,
    SchedulePatch,
    ScheduleResponse,
)
from crawlmind.scheduling.service import ScheduleService

router = APIRouter(prefix="/schedules", tags=["schedules"])
Session = Annotated[AsyncSession, Depends(get_session)]


def service(request: Request, session: AsyncSession) -> ScheduleService:
    return ScheduleService(session, request.app.state.settings)


@router.post("", response_model=ScheduleResponse, status_code=status.HTTP_201_CREATED)
async def create_schedule(
    payload: ScheduleCreate, request: Request, session: Session
) -> ScheduleResponse:
    return ScheduleResponse.model_validate(await service(request, session).create(payload))


@router.get("", response_model=SchedulePage)
async def list_schedules(
    request: Request,
    session: Session,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=200)] = 50,
    job_id: UUID | None = None,
) -> SchedulePage:
    items, total = await service(request, session).list(page, page_size, job_id)
    return SchedulePage(
        items=[ScheduleResponse.model_validate(item) for item in items],
        page=page,
        page_size=page_size,
        total=total,
    )


@router.get("/{schedule_id}", response_model=ScheduleResponse)
async def get_schedule(schedule_id: UUID, request: Request, session: Session) -> ScheduleResponse:
    return ScheduleResponse.model_validate(await service(request, session).get(schedule_id))


@router.patch("/{schedule_id}", response_model=ScheduleResponse)
async def update_schedule(
    schedule_id: UUID, payload: SchedulePatch, request: Request, session: Session
) -> ScheduleResponse:
    return ScheduleResponse.model_validate(
        await service(request, session).update(schedule_id, payload)
    )


@router.delete("/{schedule_id}", status_code=status.HTTP_204_NO_CONTENT)
async def archive_schedule(schedule_id: UUID, request: Request, session: Session) -> Response:
    await service(request, session).archive(schedule_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/{schedule_id}/enable", response_model=ScheduleResponse)
async def enable_schedule(
    schedule_id: UUID, request: Request, session: Session
) -> ScheduleResponse:
    return ScheduleResponse.model_validate(
        await service(request, session).set_enabled(schedule_id, True)
    )


@router.post("/{schedule_id}/disable", response_model=ScheduleResponse)
async def disable_schedule(
    schedule_id: UUID, request: Request, session: Session
) -> ScheduleResponse:
    return ScheduleResponse.model_validate(
        await service(request, session).set_enabled(schedule_id, False)
    )


@router.post("/{schedule_id}/trigger", response_model=ScheduleResponse)
async def trigger_schedule(
    schedule_id: UUID, request: Request, session: Session
) -> ScheduleResponse:
    return ScheduleResponse.model_validate(await service(request, session).trigger(schedule_id))


@router.get("/{schedule_id}/occurrences", response_model=OccurrencePage)
async def schedule_occurrences(
    schedule_id: UUID,
    request: Request,
    session: Session,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=200)] = 50,
) -> OccurrencePage:
    items, total = await service(request, session).occurrences(schedule_id, page, page_size)
    return OccurrencePage(
        items=[OccurrenceResponse.model_validate(item) for item in items],
        page=page,
        page_size=page_size,
        total=total,
    )
