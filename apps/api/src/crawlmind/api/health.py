"""Health endpoints."""

from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel

from crawlmind import __version__

router = APIRouter(tags=["health"])


class HealthResponse(BaseModel):
    status: Literal["ok", "ready", "alive"]
    version: str


@router.get("/health", response_model=HealthResponse)
async def health() -> HealthResponse:
    return HealthResponse(status="ok", version=__version__)


@router.get("/health/live", response_model=HealthResponse)
async def live() -> HealthResponse:
    return HealthResponse(status="alive", version=__version__)


@router.get("/health/ready", response_model=HealthResponse)
async def ready() -> HealthResponse:
    # Phase 1 has no external mandatory dependencies.
    return HealthResponse(status="ready", version=__version__)
