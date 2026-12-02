"""Dead-letter registry REST API."""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, ConfigDict
from sqlalchemy.ext.asyncio import AsyncSession

from crawlmind.api.access import request_actor
from crawlmind.api.dependencies import get_session
from crawlmind.execution.dead_letters import DeadLetterService
from crawlmind.jobs.schemas import RunResponse

router = APIRouter(prefix="/dead-letters", tags=["dead-letters"])
Session = Annotated[AsyncSession, Depends(get_session)]


class DeadLetterResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    run_id: UUID
    execution_attempt_id: UUID | None
    task_id: str
    failure_category: str
    error_code: str
    error_message: str
    attempt_count: int
    status: str
    created_at: datetime
    resolved_at: datetime | None
    replay_run_id: UUID | None


class DeadLetterPage(BaseModel):
    items: list[DeadLetterResponse]
    page: int
    page_size: int
    total: int


def service(request: Request, session: AsyncSession) -> DeadLetterService:
    return DeadLetterService(session, request.app.state.settings, request.app.state.url_policy)


@router.get("", response_model=DeadLetterPage)
async def list_dead_letters(
    request: Request,
    session: Session,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=200)] = 50,
    status: Literal["open", "resolved", "replayed"] | None = None,
    search: Annotated[str | None, Query(max_length=100)] = None,
) -> DeadLetterPage:
    items, total = await service(request, session).list(
        page, page_size, status, owner_id=request_actor(request).user.id, search=search
    )
    return DeadLetterPage(
        items=[DeadLetterResponse.model_validate(item) for item in items],
        page=page,
        page_size=page_size,
        total=total,
    )


@router.get("/{dead_letter_id}", response_model=DeadLetterResponse)
async def get_dead_letter(
    dead_letter_id: UUID, request: Request, session: Session
) -> DeadLetterResponse:
    return DeadLetterResponse.model_validate(await service(request, session).get(dead_letter_id))


@router.post("/{dead_letter_id}/replay", response_model=RunResponse, status_code=202)
async def replay_dead_letter(
    dead_letter_id: UUID, request: Request, session: Session
) -> RunResponse:
    return RunResponse.model_validate(await service(request, session).replay(dead_letter_id))


@router.post("/{dead_letter_id}/resolve", response_model=DeadLetterResponse)
async def resolve_dead_letter(
    dead_letter_id: UUID, request: Request, session: Session
) -> DeadLetterResponse:
    return DeadLetterResponse.model_validate(
        await service(request, session).resolve(dead_letter_id)
    )
