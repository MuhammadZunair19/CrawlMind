"""Worker, queue, and automation health endpoints."""

from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from crawlmind.api.dependencies import get_session
from crawlmind.jobs.errors import ResourceNotFoundError
from crawlmind.monitoring.service import MonitoringService, queue_snapshot

router = APIRouter(tags=["automation-monitoring"])
Session = Annotated[AsyncSession, Depends(get_session)]


class WorkerResponse(BaseModel):
    worker_id: str
    hostname: str
    queues: list[str]
    concurrency: int
    started_at: datetime
    last_seen_at: datetime
    status: str
    software_version: str
    active_attempts: int


@router.get("/workers", response_model=list[WorkerResponse])
async def workers(request: Request, session: Session) -> list[WorkerResponse]:
    items = await MonitoringService(session, request.app.state.settings).workers()
    return [WorkerResponse.model_validate(item) for item in items]


@router.get("/workers/{worker_id}", response_model=WorkerResponse)
async def worker(worker_id: str, request: Request, session: Session) -> WorkerResponse:
    item = await MonitoringService(session, request.app.state.settings).worker(worker_id)
    if item is None:
        raise ResourceNotFoundError("worker was not found")
    return WorkerResponse.model_validate(item)


@router.get("/queues", response_model=dict[str, Any])
async def queues(request: Request) -> dict[str, Any]:
    return await queue_snapshot(request.app.state.settings)


@router.get("/system/automation", response_model=dict[str, Any])
async def automation(request: Request, session: Session) -> dict[str, Any]:
    return await MonitoringService(session, request.app.state.settings).automation()
