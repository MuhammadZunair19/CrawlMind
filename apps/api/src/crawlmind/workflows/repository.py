"""Publication, scheduling identity, and ready-node transitions."""

from datetime import timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from crawlmind.auth.ownership import lock_active_owner
from crawlmind.config import Settings
from crawlmind.database.models import ScrapingJob, ScrapingJobVersion, TaskOutbox, utc_now
from crawlmind.database.workflows import (
    NotificationChannel,
    Workflow,
    WorkflowEvent,
    WorkflowNodeRun,
    WorkflowRun,
    WorkflowVersion,
)
from crawlmind.execution.coordinator import validate_idempotency_key
from crawlmind.jobs.errors import (
    JobConfigurationError,
    ResourceConflictError,
    ResourceNotFoundError,
)
from crawlmind.scheduling.schemas import next_cron_time

from .graph import PreparedGraph, prepare
from .message import validate_template
from .schemas import Graph, GraphPublication, NotifyConfig, ScheduleConfig, ScrapeConfig

ACTIVE_WORKFLOWS = ("pending", "queued", "running")
TERMINAL_NODES = frozenset({"succeeded", "failed", "skipped", "cancelled"})


async def get_workflow(
    session: AsyncSession, owner: UUID, workflow_id: UUID, *, lock: bool = False
) -> Workflow:
    query = select(Workflow).where(Workflow.id == workflow_id, Workflow.owner_id == owner)
    row = await session.scalar(query.with_for_update() if lock else query)
    if row is None:
        raise ResourceNotFoundError("workflow was not found")
    return row


async def get_version(session: AsyncSession, workflow_id: UUID, number: int) -> WorkflowVersion:
    row = await session.scalar(
        select(WorkflowVersion).where(
            WorkflowVersion.workflow_id == workflow_id,
            WorkflowVersion.version_number == number,
        )
    )
    if row is None:
        raise ResourceNotFoundError("workflow version was not found")
    return row


async def get_run(
    session: AsyncSession, owner: UUID, run_id: UUID, *, lock: bool = False
) -> WorkflowRun:
    query = select(WorkflowRun).where(WorkflowRun.id == run_id, WorkflowRun.owner_id == owner)
    row = await session.scalar(query.with_for_update() if lock else query)
    if row is None:
        raise ResourceNotFoundError("workflow run was not found")
    return row


async def references(
    session: AsyncSession, owner: UUID, plan: PreparedGraph, *, executing: bool = False
) -> dict[str, UUID]:
    versions: dict[str, UUID] = {}
    for key, node in plan.nodes.items():
        if node.type == "scrape_job":
            config = ScrapeConfig.model_validate(node.config)
            job = await session.scalar(
                select(ScrapingJob).where(
                    ScrapingJob.id == config.job_id,
                    ScrapingJob.owner_id == owner,
                    ScrapingJob.archived_at.is_(None),
                )
            )
            if job is None:
                raise ResourceNotFoundError("referenced scraping job was not found")
            if executing and not job.enabled:
                raise ResourceConflictError("referenced scraping job is disabled")
            version = await session.scalar(
                select(ScrapingJobVersion.id).where(
                    ScrapingJobVersion.job_id == job.id,
                    ScrapingJobVersion.version_number == (config.version or job.current_version),
                )
            )
            if version is None:
                raise ResourceNotFoundError("referenced scraping version was not found")
            versions[key] = version
        elif node.type == "notification":
            notify = NotifyConfig.model_validate(node.config)
            validate_template(notify.template)
            if notify.channel_id is not None:
                owner_channel = await session.scalar(
                    select(NotificationChannel.id).where(
                        NotificationChannel.id == notify.channel_id,
                        NotificationChannel.owner_id == owner,
                        NotificationChannel.archived_at.is_(None),
                        NotificationChannel.enabled.is_(True),
                    )
                )
                if owner_channel is None:
                    raise ResourceNotFoundError("referenced notification channel was not found")
    return versions


def schedule_config(plan: PreparedGraph) -> ScheduleConfig | None:
    trigger = plan.nodes[plan.trigger]
    return (
        ScheduleConfig.model_validate(trigger.config)
        if trigger.type == "schedule_trigger"
        else None
    )


async def publish(
    session: AsyncSession,
    settings: Settings,
    owner: UUID,
    payload: GraphPublication,
    *,
    workflow: Workflow | None = None,
    expected_revision: int | None = None,
) -> tuple[Workflow, WorkflowVersion]:
    plan = prepare(payload.graph, settings)
    if set(payload.layout) - plan.nodes.keys():
        raise JobConfigurationError("layout refers to a missing node")
    await references(session, owner, plan)
    previous = None
    if workflow is None:
        await lock_active_owner(session, owner)
        count = await session.scalar(
            select(func.count())
            .select_from(Workflow)
            .where(
                Workflow.owner_id == owner,
                Workflow.archived_at.is_(None),
            )
        )
        if int(count or 0) >= settings.workflow_max_per_user:
            raise ResourceConflictError("account workflow limit reached")
        workflow = Workflow(owner_id=owner)
        workflow.current_version = workflow.revision = 1
    else:
        if workflow.archived_at is not None or workflow.revision != expected_revision:
            raise ResourceConflictError("workflow changed before save")
        previous = await get_version(session, workflow.id, workflow.current_version)
        workflow.revision += 1
        if previous.graph_hash != plan.hash:
            workflow.current_version += 1
    previous_schedule = (
        schedule_config(prepare(Graph.model_validate(previous.graph), settings))
        if previous
        else None
    )
    schedule = schedule_config(plan)
    if not payload.enabled or schedule is None or not schedule.enabled:
        workflow.next_run_at = None
    elif workflow.next_run_at is None or previous_schedule != schedule:
        workflow.next_run_at = next_cron_time(
            schedule.cron_expression, schedule.timezone, utc_now()
        )
    workflow.name = payload.name
    workflow.description = payload.description
    workflow.enabled = payload.enabled
    workflow.layout = {key: point.model_dump() for key, point in payload.layout.items()}
    workflow.updated_at = utc_now()
    session.add(workflow)
    await session.flush()
    if previous and previous.graph_hash == plan.hash:
        return workflow, previous
    version = WorkflowVersion(
        workflow_id=workflow.id,
        version_number=workflow.current_version,
        graph=plan.graph.model_dump(mode="json"),
        graph_hash=plan.hash,
        created_by=owner,
    )
    session.add(version)
    await session.flush()
    return workflow, version


def event(
    session: AsyncSession,
    run_id: UUID,
    kind: str,
    node: WorkflowNodeRun | None = None,
    **detail: Any,
) -> None:
    session.add(
        WorkflowEvent(
            workflow_run_id=run_id,
            node_run_id=node.id if node else None,
            event_type=kind,
            detail=detail,
        )
    )


def enqueue_node(session: AsyncSession, node: WorkflowNodeRun) -> None:
    node.status = "queued"
    node.generation += 1
    node.queued_at = utc_now()
    session.add(
        TaskOutbox(
            workflow_node_run_id=node.id,
            event_key=f"workflow-node:{node.id}:{node.generation}",
            event_type="execute_workflow_node",
            status="pending",
            available_at=node.queued_at,
            payload={"node_id": str(node.id), "generation": node.generation},
        )
    )
    event(session, node.workflow_run_id, "node_queued", node, generation=node.generation)


def predecessors(
    plan: PreparedGraph, key: str, nodes: dict[str, WorkflowNodeRun]
) -> list[WorkflowNodeRun] | None:
    edges = plan.incoming[key]
    if any(nodes[edge.source].status not in TERMINAL_NODES for edge in edges):
        return None
    result = []
    seen: set[str] = set()
    for edge in edges:
        node = nodes[edge.source]
        if node.status == "skipped" and node.error_code != "dependency_failed":
            continue
        if (
            edge.branch
            and node.status == "succeeded"
            and (node.output or {}).get("branch") != edge.branch
        ):
            continue
        if edge.source not in seen:
            result.append(node)
            seen.add(edge.source)
    return result


async def advance(
    session: AsyncSession,
    settings: Settings,
    run: WorkflowRun,
    plan: PreparedGraph,
) -> None:
    if run.status not in ACTIVE_WORKFLOWS:
        return
    now = utc_now()
    nodes = {
        row.node_id: row
        for row in (
            await session.scalars(
                select(WorkflowNodeRun).where(
                    WorkflowNodeRun.workflow_run_id == run.id,
                )
            )
        ).all()
    }
    slots = settings.workflow_parallel_nodes - sum(
        row.status in {"queued", "running"} for row in nodes.values()
    )
    for key in plan.order:
        item = nodes[key]
        if item.status not in {"pending", "retrying"} or item.available_at > now:
            continue
        parents = predecessors(plan, key, nodes)
        if parents is None:
            continue
        failed = any(
            node.status in {"failed", "cancelled"} or node.error_code == "dependency_failed"
            for node in parents
        )
        if key != plan.trigger and (not parents or failed):
            item.status, item.finished_at = "skipped", now
            item.error_code = "dependency_failed" if failed else "branch_not_selected"
            event(session, run.id, "node_skipped", item, reason=item.error_code)
        elif slots > 0:
            item.input_reference = {"node_run_ids": [str(parent.id) for parent in parents]}
            enqueue_node(session, item)
            slots -= 1
    if not all(item.status in TERMINAL_NODES for item in nodes.values()):
        return
    states = {
        item.status
        for item in nodes.values()
        if item.node_type not in {"manual_trigger", "schedule_trigger"}
    }
    if run.cancellation_requested_at is not None:
        run.status = "cancelled"
    elif "failed" in states:
        run.status = "partially_succeeded" if "succeeded" in states else "failed"
    else:
        run.status = "succeeded"
    run.finished_at = now
    event(session, run.id, "run_finished", status=run.status)


async def admit(
    session: AsyncSession,
    settings: Settings,
    workflow: Workflow,
    *,
    trigger_type: str,
    idempotency_key: str | None,
) -> WorkflowRun:
    if settings.broker_url is None:
        raise ResourceConflictError("workflow execution requires a task broker")
    if workflow.archived_at or not workflow.enabled:
        raise ResourceConflictError("workflow is disabled or archived")
    try:
        key = validate_idempotency_key(idempotency_key)
    except ValueError as exc:
        raise JobConfigurationError(str(exc)) from exc
    version = await get_version(session, workflow.id, workflow.current_version)
    if key:
        existing = await session.scalar(
            select(WorkflowRun).where(
                WorkflowRun.workflow_id == workflow.id,
                WorkflowRun.idempotency_key == key,
            )
        )
        if existing is not None:
            if existing.workflow_version_id != version.id or existing.trigger_type != trigger_type:
                raise ResourceConflictError("idempotency key was used for another workflow version")
            return existing
    await lock_active_owner(session, workflow.owner_id)
    active = await session.scalar(
        select(func.count())
        .select_from(WorkflowRun)
        .where(
            WorkflowRun.owner_id == workflow.owner_id,
            WorkflowRun.status.in_(ACTIVE_WORKFLOWS),
        )
    )
    if int(active or 0) >= settings.workflow_max_active_runs:
        raise ResourceConflictError("account workflow execution limit reached")
    overlap = await session.scalar(
        select(WorkflowRun.id)
        .where(
            WorkflowRun.workflow_id == workflow.id,
            WorkflowRun.status.in_(ACTIVE_WORKFLOWS),
        )
        .limit(1)
    )
    if overlap is not None:
        raise ResourceConflictError("workflow already has an active execution")
    plan = prepare(Graph.model_validate(version.graph), settings)
    resolved = await references(session, workflow.owner_id, plan, executing=True)
    run = WorkflowRun(
        workflow_id=workflow.id,
        workflow_version_id=version.id,
        owner_id=workflow.owner_id,
        status="queued",
        trigger_type=trigger_type,
        idempotency_key=key,
        deadline_at=utc_now() + timedelta(seconds=settings.workflow_max_duration_seconds),
    )
    session.add(run)
    await session.flush()
    session.add_all(
        WorkflowNodeRun(
            workflow_run_id=run.id,
            node_id=node.id,
            node_type=node.type,
            resolved_job_version_id=resolved.get(node.id),
        )
        for node in plan.nodes.values()
    )
    await session.flush()
    event(session, run.id, "run_submitted", trigger=trigger_type)
    await advance(session, settings, run, plan)
    return run
