"""Local AI operations, proposals, health and record similarities."""

import asyncio
from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import UUID

import httpx
from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, ConfigDict, ValidationError
from sqlalchemy import Float, func, select
from sqlalchemy import cast as sql_cast
from sqlalchemy.ext.asyncio import AsyncSession

from crawlmind.ai.embeddings import SimilarRecord, similar_records
from crawlmind.ai.ollama import OllamaProvider
from crawlmind.ai.operations import OperationService
from crawlmind.ai.provider import AIError, LocalModel
from crawlmind.ai.schemas import EmbeddingRequest, ExtractionRequest, SchemaRequest, SelectorRequest
from crawlmind.api.access import request_actor
from crawlmind.api.dependencies import get_session
from crawlmind.auth.ownership import owns_operation
from crawlmind.config import Settings
from crawlmind.database.models import AIOperation, ExtractedRecord
from crawlmind.jobs.errors import ResourceNotFoundError
from crawlmind.logging import correlation_id
from crawlmind.monitoring.service import queue_snapshot

router = APIRouter(tags=["local AI"])
Session = Annotated[AsyncSession, Depends(get_session)]


class OperationSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    run_id: UUID | None
    job_id: UUID | None
    operation_type: str
    status: str
    provider: str
    model_identifier: str | None
    model_version: str | None
    prompt_name: str | None
    prompt_version: str | None
    correlation_id: str
    generation: int
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    duration_ms: int | None
    cancellation_requested_at: datetime | None
    usage: dict[str, Any] | None
    validation: dict[str, Any] | None
    error_code: str | None
    error_message: str | None


class OperationResponse(OperationSummary):
    result: dict[str, Any] | None


class Accepted(BaseModel):
    operation_id: UUID
    status: str
    status_url: str


class OperationPage(BaseModel):
    items: list[OperationSummary]
    total: int
    page: int
    page_size: int


class LocalStatus(BaseModel):
    enabled: bool
    embeddings_enabled: bool
    semantic_suggestions_enabled: bool
    state: Literal["disabled", "ready", "unavailable"]
    model: LocalModel | None = None
    error_code: str | None = None


async def inspect_model(settings: Settings) -> LocalModel:
    async with asyncio.timeout(5), httpx.AsyncClient(trust_env=False, timeout=3) as client:
        return await OllamaProvider(settings, client).inspect()


def service(request: Request) -> OperationService:
    return OperationService(
        request.app.state.database.require_session_factory(), request.app.state.settings
    )


@router.get("/ai/status")
async def ai_status(request: Request) -> LocalStatus:
    settings: Settings = request.app.state.settings
    result = LocalStatus(
        enabled=settings.ai_enabled,
        embeddings_enabled=settings.embeddings_enabled,
        semantic_suggestions_enabled=settings.semantic_dedup_enabled,
        state="disabled",
    )
    if settings.ai_enabled:
        try:
            result.model = await inspect_model(settings)
            result.state = "ready"
        except (AIError, TimeoutError) as exc:
            result.state = "unavailable"
            result.error_code = exc.code if isinstance(exc, AIError) else "ai_timeout"
    return result


@router.get("/ai/models")
async def ai_models(request: Request) -> list[LocalModel]:
    status = await ai_status(request)
    if not status.enabled:
        raise AIError("ai_disabled", "Local AI is disabled")
    if status.model is None:
        raise AIError(
            status.error_code or "ai_unavailable", "Configured local model is unavailable"
        )
    return [status.model]


async def submit(request: Request, kind: str, data: dict[str, Any]) -> Accepted:
    settings: Settings = request.app.state.settings
    if not (settings.embeddings_enabled if kind == "embedding" else settings.ai_enabled):
        raise AIError("ai_disabled", "This local AI capability is disabled")
    operation = await service(request).submit(
        kind, data, correlation_id.get() or "ai-request", owner_id=request_actor(request).user.id
    )
    return Accepted(
        operation_id=operation.id,
        status=operation.status,
        status_url=f"/api/v1/ai/operations/{operation.id}",
    )


@router.post("/ai/schema/generate", status_code=202)
async def generate_schema(payload: SchemaRequest, request: Request) -> Accepted:
    return await submit(request, "schema", payload.model_dump(mode="json"))


@router.post("/ai/selectors/generate", status_code=202)
async def generate_selectors(payload: SelectorRequest, request: Request) -> Accepted:
    return await submit(request, "selectors", payload.model_dump(mode="json"))


@router.post("/ai/extract", status_code=202)
async def extract_page(payload: ExtractionRequest, request: Request) -> Accepted:
    return await submit(request, "extract", payload.model_dump(mode="json"))


@router.get("/ai/operations")
async def list_ai_operations(
    request: Request,
    session: Session,
    page: Annotated[int, Query(ge=1, le=100000)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
    status: Literal["queued", "running", "succeeded", "failed", "cancelled"] | None = None,
    operation_type: Literal["schema", "selectors", "extract", "embedding", "job_extract"]
    | None = None,
    job_id: UUID | None = None,
) -> OperationPage:
    conditions = [owns_operation(request_actor(request).user.id)]
    if status is not None:
        conditions.append(AIOperation.status == status)
    if operation_type is not None:
        conditions.append(AIOperation.operation_type == operation_type)
    if job_id is not None:
        conditions.append(AIOperation.job_id == job_id)
    rows = await session.scalars(
        select(AIOperation)
        .where(*conditions)
        .order_by(AIOperation.created_at.desc(), AIOperation.id)
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    count = await session.scalar(select(func.count()).select_from(AIOperation).where(*conditions))
    return OperationPage(
        items=[OperationSummary.model_validate(row) for row in rows],
        total=count or 0,
        page=page,
        page_size=page_size,
    )


@router.get("/ai/metrics")
async def ai_metrics(request: Request, session: Session) -> dict[str, Any]:
    actor = request_actor(request)
    ownership = owns_operation(actor.user.id)
    usage_fields = (
        "inference_ms",
        "calls",
        "completed_calls",
        "retries",
        "input_tokens",
        "output_tokens",
        "model_load_ms",
        "provider_total_ms",
        "embedding_ms",
        "semantic_candidates",
    )
    usage = (
        (
            await session.execute(
                select(
                    *[
                        func.sum(sql_cast(AIOperation.usage[name].as_string(), Float)).label(name)
                        for name in usage_fields
                    ]
                ).where(ownership)
            )
        )
        .mappings()
        .one()
    )
    outcomes = (
        await session.execute(
            select(AIOperation.status, func.count()).where(ownership).group_by(AIOperation.status)
        )
    ).all()
    errors = (
        await session.execute(
            select(AIOperation.error_code, func.count())
            .where(ownership, AIOperation.error_code.is_not(None))
            .group_by(AIOperation.error_code)
        )
    ).all()
    proposals, rejected = (
        await session.execute(
            select(
                func.sum(AIOperation.validation["proposals"].as_integer()),
                func.sum(AIOperation.validation["rejected"].as_integer()),
            ).where(ownership)
        )
    ).one()
    queues = (
        await queue_snapshot(request.app.state.settings) if actor.user.role == "admin" else None
    )
    return {
        "operations_submitted": sum(count for _, count in outcomes),
        "statuses": {status: count for status, count in outcomes},
        "errors": {code: count for code, count in errors},
        "usage_totals": dict(usage),
        "grounding": {
            "proposed_values": proposals or 0,
            "rejected_values": rejected or 0,
            "rejection_rate": (rejected or 0) / proposals if proposals else None,
        },
        "queue_depth": (queues.get("queues") or {}).get("ai") if queues else None,
        "queue_state": queues["state"] if queues else "restricted",
    }


@router.get("/ai/operations/{operation_id}")
async def get_operation(operation_id: UUID, session: Session) -> OperationResponse:
    operation = await session.get(AIOperation, operation_id)
    if operation is None:
        raise ResourceNotFoundError("AI operation was not found")
    return OperationResponse.model_validate(operation)


@router.post("/ai/operations/{operation_id}/cancel")
async def cancel_operation(operation_id: UUID, request: Request) -> OperationResponse:
    return OperationResponse.model_validate(await service(request).cancel(operation_id))


@router.get("/ai/proposals/{proposal_id}")
async def get_proposal(proposal_id: UUID, session: Session) -> OperationResponse:
    operation = await session.get(AIOperation, proposal_id)
    if operation is None or operation.operation_type not in {"schema", "selectors"}:
        raise ResourceNotFoundError("AI proposal was not found")
    return OperationResponse.model_validate(operation)


@router.post("/records/{record_id}/embedding", status_code=202)
async def embed_record(record_id: UUID, payload: EmbeddingRequest, request: Request) -> Accepted:
    return await submit(
        request, "embedding", {"record_id": str(record_id), "fields": payload.fields}
    )


@router.get("/records/{record_id}/similar")
async def get_similar_records(
    record_id: UUID,
    request: Request,
    session: Session,
    fields: Annotated[str, Query(min_length=1, max_length=650)],
    limit: Annotated[int, Query(ge=1, le=50)] = 10,
) -> list[SimilarRecord]:
    try:
        payload = EmbeddingRequest(fields=fields.split(","))
    except ValidationError as exc:
        raise AIError("embedding_invalid", "Comparison fields must be unique field names") from exc
    record = await session.get(ExtractedRecord, record_id)
    if record is None:
        raise ResourceNotFoundError("record was not found")
    return await similar_records(session, record, payload.fields, request.app.state.settings, limit)
