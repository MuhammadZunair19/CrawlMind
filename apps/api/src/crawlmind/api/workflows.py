"""Authenticated workflow publication, execution, and history endpoints."""

from datetime import datetime, timedelta
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Request, Response
from pydantic import BaseModel, ConfigDict
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from crawlmind.api.access import CurrentActor, settings_for
from crawlmind.api.dependencies import get_session
from crawlmind.database.models import ScrapingJob, ScrapingJobVersion, utc_now
from crawlmind.database.workflows import (
    ChangeEvent,
    NotificationDelivery,
    Workflow,
    WorkflowArtifact,
    WorkflowEvent,
    WorkflowNodeRun,
    WorkflowOccurrence,
    WorkflowRun,
    WorkflowVersion,
)
from crawlmind.jobs.errors import JobConfigurationError, ResourceNotFoundError
from crawlmind.workflows.engine import cancel
from crawlmind.workflows.graph import NodeDefinition, node_definitions, prepare
from crawlmind.workflows.repository import (
    ACTIVE_WORKFLOWS,
    admit,
    get_run,
    get_version,
    get_workflow,
    publish,
    references,
)
from crawlmind.workflows.schemas import (
    Graph,
    GraphPublication,
    GraphUpdate,
    Position,
    Restore,
    TemplateInput,
)
from crawlmind.workflows.templates import TEMPLATES, Template, get_template, instantiate

router = APIRouter(tags=["workflows"])
Session = Annotated[AsyncSession, Depends(get_session)]
Offset = Annotated[int, Query(ge=0, le=100_000)]
Limit = Annotated[int, Query(ge=1, le=100)]


class Resource(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    created_at: datetime


class WorkflowSummary(Resource):
    name: str
    description: str
    enabled: bool
    current_version: int
    revision: int
    next_run_at: datetime | None
    archived_at: datetime | None
    updated_at: datetime


class Version(Resource):
    version_number: int
    graph_hash: str
    workflow_id: UUID


class VersionDetail(Version):
    graph: Graph


class WorkflowDetail(WorkflowSummary):
    graph: Graph
    layout: dict[str, Position]


class Run(Resource):
    workflow_id: UUID
    workflow_version_id: UUID
    trigger_type: str
    status: str
    started_at: datetime | None
    finished_at: datetime | None
    cancellation_requested_at: datetime | None
    deadline_at: datetime


class RunDetail(Run):
    name: str
    version_number: int
    graph: Graph
    layout: dict[str, Position]


class Node(Resource):
    node_id: str
    node_type: str
    status: str
    attempt_count: int
    resolved_job_version_id: UUID | None
    linked_scraping_run_id: UUID | None
    recovery_attempt_id: UUID | None = None
    input_reference: dict[str, Any] | None
    output: dict[str, Any] | None
    error_code: str | None
    started_at: datetime | None
    finished_at: datetime | None
    delivery_status: str | None = None


class Event(Resource):
    node_run_id: UUID | None
    event_type: str
    detail: dict[str, Any]


class Occurrence(Resource):
    run_id: UUID | None
    scheduled_for: datetime
    status: str
    reason: str | None


class Validation(BaseModel):
    execution_order: list[str]
    graph_hash: str


class WorkflowOverview(BaseModel):
    total_workflows: int
    enabled_workflows: int
    active_runs: int
    successful_runs: int
    failed_runs: int
    recent_change_events: int
    deliveries: dict[str, int]
    upcoming: list[WorkflowSummary]


def workflow_payload(workflow: Workflow, version: WorkflowVersion) -> WorkflowDetail:
    return WorkflowDetail(
        **WorkflowSummary.model_validate(workflow).model_dump(),
        graph=Graph.model_validate(version.graph),
        layout={key: Position.model_validate(point) for key, point in workflow.layout.items()},
    )


@router.get("/workflow-node-types")
async def list_node_types(request: Request, actor: CurrentActor) -> list[NodeDefinition]:
    return node_definitions(settings_for(request))


@router.post("/workflows/validate")
async def validate_workflow(
    payload: GraphPublication, request: Request, actor: CurrentActor, session: Session
) -> Validation:
    plan = prepare(payload.graph, settings_for(request))
    if set(payload.layout) - plan.nodes.keys():
        raise JobConfigurationError("layout refers to a missing node")
    await references(session, actor.user.id, plan)
    return Validation(execution_order=plan.order, graph_hash=plan.hash)


@router.post("/workflows", status_code=201)
async def create_workflow(
    payload: GraphPublication, request: Request, actor: CurrentActor, session: Session
) -> WorkflowDetail:
    workflow, version = await publish(session, settings_for(request), actor.user.id, payload)
    result = workflow_payload(workflow, version)
    await session.commit()
    return result


@router.get("/workflows")
async def list_workflows(
    actor: CurrentActor,
    session: Session,
    offset: Offset = 0,
    limit: Limit = 25,
    archived: bool = False,
) -> list[WorkflowSummary]:
    query = select(Workflow).where(Workflow.owner_id == actor.user.id)
    if not archived:
        query = query.where(Workflow.archived_at.is_(None))
    rows = await session.scalars(
        query.order_by(Workflow.updated_at.desc(), Workflow.id).offset(offset).limit(limit)
    )
    return [WorkflowSummary.model_validate(row) for row in rows]


@router.get("/workflows/{workflow_id}")
async def workflow_detail(
    workflow_id: UUID, actor: CurrentActor, session: Session
) -> WorkflowDetail:
    workflow = await get_workflow(session, actor.user.id, workflow_id)
    return workflow_payload(
        workflow, await get_version(session, workflow.id, workflow.current_version)
    )


@router.patch("/workflows/{workflow_id}")
async def edit_workflow(
    workflow_id: UUID,
    payload: GraphUpdate,
    request: Request,
    actor: CurrentActor,
    session: Session,
) -> WorkflowDetail:
    workflow = await get_workflow(session, actor.user.id, workflow_id, lock=True)
    row, version = await publish(
        session,
        settings_for(request),
        actor.user.id,
        payload,
        workflow=workflow,
        expected_revision=payload.expected_revision,
    )
    response = workflow_payload(row, version)
    await session.commit()
    return response


@router.delete("/workflows/{workflow_id}", status_code=204)
async def archive_workflow(workflow_id: UUID, actor: CurrentActor, session: Session) -> Response:
    workflow = await get_workflow(session, actor.user.id, workflow_id, lock=True)
    if workflow.archived_at is None:
        workflow.archived_at = workflow.updated_at = utc_now()
        workflow.next_run_at, workflow.enabled = None, False
        workflow.revision += 1
    await session.commit()
    return Response(status_code=204)


@router.get("/workflows/{workflow_id}/versions")
async def versions(
    workflow_id: UUID,
    actor: CurrentActor,
    session: Session,
    offset: Offset = 0,
    limit: Limit = 25,
) -> list[Version]:
    workflow = await get_workflow(session, actor.user.id, workflow_id)
    rows = await session.scalars(
        select(WorkflowVersion)
        .where(WorkflowVersion.workflow_id == workflow.id)
        .order_by(WorkflowVersion.version_number.desc())
        .offset(offset)
        .limit(limit)
    )
    return [Version.model_validate(row) for row in rows]


@router.get("/workflows/{workflow_id}/versions/{version}")
async def version_detail(
    workflow_id: UUID, version: int, actor: CurrentActor, session: Session
) -> VersionDetail:
    await get_workflow(session, actor.user.id, workflow_id)
    return VersionDetail.model_validate(await get_version(session, workflow_id, version))


@router.post("/workflows/{workflow_id}/versions/{version}/restore")
async def restore_version(
    workflow_id: UUID,
    version: int,
    payload: Restore,
    request: Request,
    actor: CurrentActor,
    session: Session,
) -> WorkflowDetail:
    workflow = await get_workflow(session, actor.user.id, workflow_id, lock=True)
    previous = await get_version(session, workflow_id, version)
    graph = Graph.model_validate(previous.graph)
    keys = {node.id for node in graph.nodes}
    restored = GraphPublication(
        name=workflow.name,
        description=workflow.description,
        enabled=workflow.enabled,
        graph=graph,
        layout={
            key: Position.model_validate(value)
            for key, value in workflow.layout.items()
            if key in keys
        },
    )
    row, active = await publish(
        session,
        settings_for(request),
        actor.user.id,
        restored,
        workflow=workflow,
        expected_revision=payload.expected_revision,
    )
    result = workflow_payload(row, active)
    await session.commit()
    return result


@router.post("/workflows/{workflow_id}/execute", status_code=202)
async def execute_workflow(
    workflow_id: UUID,
    request: Request,
    actor: CurrentActor,
    session: Session,
    idempotency_key: Annotated[str | None, Header()] = None,
) -> Run:
    workflow = await get_workflow(session, actor.user.id, workflow_id, lock=True)
    run = await admit(
        session,
        settings_for(request),
        workflow,
        trigger_type="manual",
        idempotency_key=idempotency_key,
    )
    response = Run.model_validate(run)
    await session.commit()
    return response


@router.get("/workflows/{workflow_id}/runs")
async def runs(
    workflow_id: UUID,
    actor: CurrentActor,
    session: Session,
    offset: Offset = 0,
    limit: Limit = 25,
    status: str | None = None,
) -> list[Run]:
    await get_workflow(session, actor.user.id, workflow_id)
    query = select(WorkflowRun).where(
        WorkflowRun.workflow_id == workflow_id, WorkflowRun.owner_id == actor.user.id
    )
    if status is not None:
        query = query.where(WorkflowRun.status == status)
    rows = await session.scalars(
        query.order_by(WorkflowRun.created_at.desc(), WorkflowRun.id).offset(offset).limit(limit)
    )
    return [Run.model_validate(row) for row in rows]


@router.get("/workflows/{workflow_id}/occurrences")
async def occurrences(
    workflow_id: UUID,
    actor: CurrentActor,
    session: Session,
    offset: Offset = 0,
    limit: Limit = 25,
) -> list[Occurrence]:
    await get_workflow(session, actor.user.id, workflow_id)
    rows = await session.scalars(
        select(WorkflowOccurrence)
        .where(WorkflowOccurrence.workflow_id == workflow_id)
        .order_by(WorkflowOccurrence.scheduled_for.desc())
        .offset(offset)
        .limit(limit)
    )
    return [Occurrence.model_validate(row) for row in rows]


@router.get("/workflow-runs/{run_id}")
async def run_detail(run_id: UUID, actor: CurrentActor, session: Session) -> RunDetail:
    run = await get_run(session, actor.user.id, run_id)
    workflow = await get_workflow(session, actor.user.id, run.workflow_id)
    version = await session.get(WorkflowVersion, run.workflow_version_id)
    if version is None or version.workflow_id != workflow.id:
        raise ResourceNotFoundError("workflow version was not found")
    current = workflow_payload(workflow, version)
    return RunDetail(
        **Run.model_validate(run).model_dump(),
        name=current.name,
        graph=current.graph,
        layout=current.layout,
        version_number=version.version_number,
    )


@router.get("/workflow-runs/{run_id}/nodes")
async def nodes(run_id: UUID, actor: CurrentActor, session: Session) -> list[Node]:
    from crawlmind.database.models import RecoveryAttempt

    await get_run(session, actor.user.id, run_id)
    recovery = (
        select(RecoveryAttempt.id)
        .where(
            RecoveryAttempt.original_run_id == WorkflowNodeRun.linked_scraping_run_id,
        )
        .order_by(RecoveryAttempt.created_at.desc())
        .limit(1)
        .scalar_subquery()
    )
    rows = await session.execute(
        select(WorkflowNodeRun, NotificationDelivery.status, recovery)
        .outerjoin(
            NotificationDelivery,
            (NotificationDelivery.node_run_id == WorkflowNodeRun.id)
            & (NotificationDelivery.owner_id == actor.user.id),
        )
        .where(WorkflowNodeRun.workflow_run_id == run_id)
        .order_by(WorkflowNodeRun.node_id)
    )
    summary_fields = {"kind", "source_run_id", "job_id", "branch", "amount", "artifact_id"}
    return [
        Node.model_validate(row).model_copy(
            update={
                "output": {key: value for key, value in row.output.items() if key in summary_fields}
                if row.output
                else None,
                "delivery_status": delivery_status,
                "recovery_attempt_id": recovery_attempt_id,
            }
        )
        for row, delivery_status, recovery_attempt_id in rows
    ]


@router.get("/workflow-runs/{run_id}/events")
async def events(
    run_id: UUID,
    actor: CurrentActor,
    session: Session,
    offset: Offset = 0,
    limit: Limit = 100,
) -> list[Event]:
    await get_run(session, actor.user.id, run_id)
    rows = await session.scalars(
        select(WorkflowEvent)
        .where(WorkflowEvent.workflow_run_id == run_id)
        .order_by(WorkflowEvent.created_at.desc(), WorkflowEvent.id)
        .offset(offset)
        .limit(limit)
    )
    return [Event.model_validate(row) for row in rows]


@router.post("/workflow-runs/{run_id}/cancel")
async def cancel_workflow(run_id: UUID, actor: CurrentActor, session: Session) -> Run:
    run = await get_run(session, actor.user.id, run_id, lock=True)
    await cancel(session, run)
    response = Run.model_validate(run)
    await session.commit()
    return response


@router.get("/workflow-runs/{run_id}/artifacts/{artifact_id}", response_class=Response)
async def download_workflow_artifact(
    run_id: UUID, artifact_id: UUID, actor: CurrentActor, session: Session
) -> Response:
    await get_run(session, actor.user.id, run_id)
    artifact = await session.scalar(
        select(WorkflowArtifact)
        .join(
            WorkflowNodeRun,
            WorkflowNodeRun.id == WorkflowArtifact.node_run_id,
        )
        .where(
            WorkflowArtifact.id == artifact_id,
            WorkflowArtifact.expires_at > utc_now(),
            WorkflowNodeRun.workflow_run_id == run_id,
        )
    )
    if artifact is None:
        raise ResourceNotFoundError("workflow artifact was not found or expired")
    return Response(
        artifact.content,
        media_type="text/csv" if artifact.format == "csv" else "application/json",
        headers={
            "Content-Disposition": (
                f'attachment; filename="workflow-{artifact.id}.{artifact.format}"'
            ),
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get("/workflow-templates")
async def list_workflow_templates(actor: CurrentActor) -> list[Template]:
    return list(TEMPLATES.values())


@router.get("/workflow-templates/{template_id}")
async def workflow_template(template_id: str, actor: CurrentActor) -> Template:
    return get_template(template_id)


@router.post("/workflow-templates/{template_id}/instantiate", status_code=201)
async def instantiate_template(
    template_id: str,
    payload: TemplateInput,
    request: Request,
    actor: CurrentActor,
    session: Session,
) -> WorkflowDetail:
    template = get_template(template_id)
    if template.requires_hybrid:
        job_version = await session.scalar(
            select(ScrapingJobVersion)
            .join(
                ScrapingJob,
                ScrapingJob.id == ScrapingJobVersion.job_id,
            )
            .where(
                ScrapingJob.id == payload.job_id,
                ScrapingJob.owner_id == actor.user.id,
                ScrapingJobVersion.version_number == ScrapingJob.current_version,
            )
        )
        if job_version is None or job_version.configuration.get("extraction_strategy") != "hybrid":
            raise JobConfigurationError(
                "choose an owned job with a current hybrid extraction version"
            )
    settings = settings_for(request)
    definition = instantiate(
        template, payload, (settings.workflow_schedule_minimum_seconds + 59) // 60
    )
    workflow, version = await publish(session, settings, actor.user.id, definition)
    response = workflow_payload(workflow, version)
    await session.commit()
    return response


@router.get("/workflow-overview")
async def workflow_overview(actor: CurrentActor, session: Session) -> WorkflowOverview:
    owner = actor.user.id
    base = (Workflow.owner_id == owner, Workflow.archived_at.is_(None))
    totals = dict(
        (
            await session.execute(
                select(Workflow.enabled, func.count()).where(*base).group_by(Workflow.enabled),
            )
        )
        .tuples()
        .all()
    )
    counts = dict(
        (
            await session.execute(
                select(WorkflowRun.status, func.count())
                .where(
                    WorkflowRun.owner_id == owner,
                )
                .group_by(WorkflowRun.status)
            )
        )
        .tuples()
        .all()
    )
    delivery_counts = dict(
        (
            await session.execute(
                select(NotificationDelivery.status, func.count())
                .where(
                    NotificationDelivery.owner_id == owner,
                )
                .group_by(NotificationDelivery.status)
            )
        )
        .tuples()
        .all()
    )
    recent = await session.scalar(
        select(func.count())
        .select_from(ChangeEvent)
        .where(
            ChangeEvent.owner_id == owner,
            ChangeEvent.created_at >= utc_now() - timedelta(days=7),
        )
    )
    upcoming = await session.scalars(
        select(Workflow)
        .where(*base, Workflow.enabled.is_(True), Workflow.next_run_at.is_not(None))
        .order_by(Workflow.next_run_at, Workflow.id)
        .limit(6)
    )
    return WorkflowOverview(
        total_workflows=sum(totals.values()),
        enabled_workflows=totals.get(True, 0),
        active_runs=sum(counts.get(state, 0) for state in ACTIVE_WORKFLOWS),
        successful_runs=counts.get("succeeded", 0),
        failed_runs=counts.get("failed", 0),
        deliveries=delivery_counts,
        recent_change_events=recent or 0,
        upcoming=[WorkflowSummary.model_validate(row) for row in upcoming],
    )
