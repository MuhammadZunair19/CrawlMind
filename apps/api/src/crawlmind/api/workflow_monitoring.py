"""Private monitoring data and encrypted notification channel management."""

from datetime import UTC, datetime
from typing import Annotated, Any
from uuid import UUID

from cryptography.fernet import InvalidToken
from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import Field
from sqlalchemy import func, select

from crawlmind.api.access import CurrentActor, settings_for
from crawlmind.api.workflows import Limit, Offset, Resource, Session
from crawlmind.auth.ownership import assert_owner, lock_active_owner, owned_jobs
from crawlmind.database.models import RunRecordObservation, ScrapingJob, ScrapingRun, utc_now
from crawlmind.database.workflows import (
    ChangeEvent,
    MonitoringBaseline,
    MonitoringRule,
    NotificationChannel,
    NotificationDelivery,
    Workflow,
    WorkflowVersion,
)
from crawlmind.jobs.errors import (
    JobConfigurationError,
    ResourceConflictError,
    ResourceNotFoundError,
)
from crawlmind.workflows.message import render_template
from crawlmind.workflows.notifications import cipher, get_channel, make_delivery, update_channel
from crawlmind.workflows.processing import WorkflowFailure, number
from crawlmind.workflows.schemas import (
    ChannelInput,
    Contract,
    EventFilters,
    FieldName,
    Graph,
    Rule,
    RuleCreate,
    RuleUpdate,
    ScrapeConfig,
)

router = APIRouter(tags=["workflow monitoring"])


class MonitoringRuleView(Resource):
    job_id: UUID
    rule: Rule
    enabled: bool


class Change(Resource):
    job_id: UUID
    source_run_id: UUID
    record_id: UUID
    field: str | None
    change_type: str
    detail: dict[str, Any]


class Channel(Resource):
    name: str
    channel_type: str
    enabled: bool


class Delivery(Resource):
    channel_id: UUID | None
    job_id: UUID | None
    node_run_id: UUID | None
    provider: str
    status: str
    attempt_count: int
    delivered_at: datetime | None
    error_code: str | None
    message: str


class Preview(Contract):
    template: str = Field(min_length=1, max_length=1500)


class PreviewResult(Contract):
    message: str


class MonitoredJob(Contract):
    id: UUID
    name: str
    last_successful_check: datetime | None = None
    next_check: datetime | None = None
    baseline_id: UUID | None = None


class ObservationPoint(Contract):
    source_run_id: UUID
    record_id: UUID
    observed_at: datetime
    value: str


@router.post("/monitoring-rules", status_code=201)
async def create_rule(
    payload: RuleCreate, actor: CurrentActor, session: Session
) -> MonitoringRuleView:
    owner = actor.user.id
    await assert_owner(session, owned_jobs(owner).where(ScrapingJob.id == payload.job_id))
    await lock_active_owner(session, owner)
    total = await session.scalar(
        select(func.count())
        .select_from(MonitoringRule)
        .where(
            MonitoringRule.owner_id == owner,
            MonitoringRule.job_id == payload.job_id,
        )
    )
    if int(total or 0) >= 100:
        raise ResourceConflictError("monitoring rule limit reached")
    item = MonitoringRule(
        owner_id=owner,
        job_id=payload.job_id,
        enabled=payload.enabled,
        rule=payload.model_dump(mode="json", exclude={"job_id", "enabled"}),
    )
    session.add(item)
    await session.flush()
    response = MonitoringRuleView.model_validate(item)
    await session.commit()
    return response


@router.get("/monitoring-rules")
async def list_rules(
    actor: CurrentActor,
    session: Session,
    job_id: UUID | None = None,
    offset: Offset = 0,
    limit: Limit = 25,
) -> list[MonitoringRuleView]:
    query = select(MonitoringRule).where(MonitoringRule.owner_id == actor.user.id)
    if job_id:
        query = query.where(MonitoringRule.job_id == job_id)
    items = await session.scalars(
        query.order_by(MonitoringRule.created_at.desc(), MonitoringRule.id)
        .offset(offset)
        .limit(limit)
    )
    return [MonitoringRuleView.model_validate(item) for item in items]


async def owned_rule(session: Session, owner: UUID, rule_id: UUID) -> MonitoringRule:
    item = await session.scalar(
        select(MonitoringRule)
        .where(
            MonitoringRule.id == rule_id,
            MonitoringRule.owner_id == owner,
        )
        .with_for_update()
    )
    if item is None:
        raise ResourceNotFoundError("monitoring rule was not found")
    return item


@router.patch("/monitoring-rules/{rule_id}")
async def edit_rule(
    rule_id: UUID, payload: RuleUpdate, actor: CurrentActor, session: Session
) -> MonitoringRuleView:
    item = await owned_rule(session, actor.user.id, rule_id)
    item.rule = payload.model_dump(mode="json", exclude={"enabled"})
    item.enabled = payload.enabled
    result = MonitoringRuleView.model_validate(item)
    await session.commit()
    return result


@router.delete("/monitoring-rules/{rule_id}", status_code=204)
async def delete_rule(rule_id: UUID, actor: CurrentActor, session: Session) -> Response:
    await session.delete(await owned_rule(session, actor.user.id, rule_id))
    await session.commit()
    return Response(status_code=204)


@router.get("/change-events")
async def list_changes(
    actor: CurrentActor,
    session: Session,
    filters: Annotated[EventFilters, Depends()],
    offset: Offset = 0,
    limit: Limit = 25,
) -> list[Change]:
    query = select(ChangeEvent).where(ChangeEvent.owner_id == actor.user.id)
    if filters.job_id:
        query = query.where(ChangeEvent.job_id == filters.job_id)
    if filters.field:
        query = query.where(ChangeEvent.field == filters.field)
    if filters.change_type:
        query = query.where(ChangeEvent.change_type == filters.change_type)
    if filters.after:
        query = query.where(
            ChangeEvent.created_at >= datetime.combine(filters.after, datetime.min.time(), UTC)
        )
    if filters.before:
        query = query.where(
            ChangeEvent.created_at <= datetime.combine(filters.before, datetime.max.time(), UTC)
        )
    rows = await session.scalars(
        query.order_by(ChangeEvent.created_at.desc(), ChangeEvent.id).offset(offset).limit(limit)
    )
    return [Change.model_validate(row) for row in rows]


@router.get("/monitored-jobs")
async def monitored_jobs(actor: CurrentActor, session: Session) -> list[MonitoredJob]:
    owner = actor.user.id
    pairs = await session.execute(
        select(Workflow, WorkflowVersion)
        .join(
            WorkflowVersion,
            (WorkflowVersion.workflow_id == Workflow.id)
            & (WorkflowVersion.version_number == Workflow.current_version),
        )
        .where(Workflow.owner_id == owner, Workflow.archived_at.is_(None))
    )
    next_checks: dict[UUID, datetime | None] = {}
    for workflow, version in pairs:
        graph = Graph.model_validate(version.graph)
        upstream: dict[str, list[str]] = {node.id: [] for node in graph.nodes}
        for edge in graph.edges:
            upstream[edge.target].append(edge.source)
        by_id = {node.id: node for node in graph.nodes}
        frontier = [node.id for node in graph.nodes if node.type == "change_detection"]
        visited: set[str] = set()
        while frontier:
            key = frontier.pop()
            if key in visited:
                continue
            visited.add(key)
            node = by_id[key]
            if node.type == "scrape_job":
                job_id = ScrapeConfig.model_validate(node.config).job_id
                found = next_checks.setdefault(job_id, None)
                if workflow.next_run_at and (found is None or workflow.next_run_at < found):
                    next_checks[job_id] = workflow.next_run_at
            frontier.extend(upstream[key])
    jobs = await session.scalars(
        select(ScrapingJob)
        .where(
            ScrapingJob.owner_id == owner,
            ScrapingJob.archived_at.is_(None),
            (ScrapingJob.id.in_(next_checks))
            | (
                ScrapingJob.id.in_(
                    select(MonitoringRule.job_id).where(MonitoringRule.owner_id == owner)
                )
            ),
        )
        .order_by(ScrapingJob.name)
        .limit(100)
    )
    result = []
    for job in jobs:
        baseline = await session.scalar(
            select(MonitoringBaseline)
            .join(
                ScrapingRun,
                ScrapingRun.id == MonitoringBaseline.source_run_id,
            )
            .where(ScrapingRun.job_id == job.id)
            .order_by(MonitoringBaseline.checked_at.desc())
            .limit(1)
        )
        result.append(
            MonitoredJob(
                id=job.id,
                name=job.name,
                next_check=next_checks.get(job.id),
                last_successful_check=baseline.checked_at if baseline else None,
                baseline_id=baseline.source_run_id if baseline else None,
            )
        )
    return result


@router.get("/monitored-jobs/{job_id}/observations")
async def history(
    job_id: UUID,
    field: FieldName,
    actor: CurrentActor,
    session: Session,
    record_id: UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> list[ObservationPoint]:
    await assert_owner(session, owned_jobs(actor.user.id).where(ScrapingJob.id == job_id))
    value = RunRecordObservation.observed_data[field].as_string()
    base = (
        ScrapingRun.job_id == job_id,
        ScrapingRun.status == "succeeded",
        func.length(value) <= 100,
    )
    if record_id is None:
        record_id = await session.scalar(
            select(RunRecordObservation.record_id)
            .join(
                ScrapingRun,
                ScrapingRun.id == RunRecordObservation.run_id,
            )
            .where(*base)
            .order_by(ScrapingRun.created_at.desc(), RunRecordObservation.record_id)
            .limit(1)
        )
    rows = await session.execute(
        select(
            RunRecordObservation.run_id,
            RunRecordObservation.record_id,
            ScrapingRun.created_at,
            value,
        )
        .join(ScrapingRun, ScrapingRun.id == RunRecordObservation.run_id)
        .where(
            *base,
            RunRecordObservation.record_id == record_id,
        )
        .order_by(ScrapingRun.created_at.desc())
        .limit(limit)
    )
    return [
        ObservationPoint(source_run_id=run_id, record_id=rid, observed_at=when, value=str(numeric))
        for run_id, rid, when, raw in reversed(rows.all())
        if (numeric := number(raw)) is not None
    ]


@router.post("/notification-channels", status_code=201)
async def create_channel(
    payload: ChannelInput, request: Request, actor: CurrentActor, session: Session
) -> Channel:
    owner, settings = actor.user.id, settings_for(request)
    await lock_active_owner(session, owner)
    total = await session.scalar(
        select(func.count())
        .select_from(NotificationChannel)
        .where(
            NotificationChannel.owner_id == owner,
            NotificationChannel.archived_at.is_(None),
        )
    )
    if int(total or 0) >= settings.notification_max_channels:
        raise ResourceConflictError("notification channel limit reached")
    channel = NotificationChannel(owner_id=owner)
    update_channel(settings, channel, payload)
    session.add(channel)
    await session.flush()
    response = Channel.model_validate(channel)
    await session.commit()
    return response


@router.get("/notification-channels")
async def channels(
    actor: CurrentActor, session: Session, offset: Offset = 0, limit: Limit = 25
) -> list[Channel]:
    rows = await session.scalars(
        select(NotificationChannel)
        .where(
            NotificationChannel.owner_id == actor.user.id,
            NotificationChannel.archived_at.is_(None),
        )
        .order_by(NotificationChannel.created_at.desc(), NotificationChannel.id)
        .offset(offset)
        .limit(limit)
    )
    return [Channel.model_validate(row) for row in rows]


@router.patch("/notification-channels/{channel_id}")
async def edit_channel(
    channel_id: UUID,
    payload: ChannelInput,
    request: Request,
    actor: CurrentActor,
    session: Session,
) -> Channel:
    channel = await get_channel(session, actor.user.id, channel_id, lock=True)
    update_channel(settings_for(request), channel, payload)
    result = Channel.model_validate(channel)
    await session.commit()
    return result


@router.delete("/notification-channels/{channel_id}", status_code=204)
async def archive_channel(channel_id: UUID, actor: CurrentActor, session: Session) -> Response:
    channel = await get_channel(session, actor.user.id, channel_id, lock=True)
    channel.enabled, channel.archived_at = False, utc_now()
    channel.encrypted_configuration = None
    await session.commit()
    return Response(status_code=204)


@router.post("/notification-channels/{channel_id}/rotate")
async def rotate_channel(
    channel_id: UUID, request: Request, actor: CurrentActor, session: Session
) -> Channel:
    channel = await get_channel(session, actor.user.id, channel_id, lock=True)
    if channel.encrypted_configuration:
        try:
            channel.encrypted_configuration = (
                cipher(settings_for(request))
                .rotate(channel.encrypted_configuration.encode())
                .decode()
            )
        except InvalidToken as exc:
            raise JobConfigurationError(
                "existing channel configuration cannot be decrypted"
            ) from exc
    result = Channel.model_validate(channel)
    await session.commit()
    return result


@router.post("/notification-preview")
async def preview(payload: Preview, actor: CurrentActor) -> PreviewResult:
    return PreviewResult(
        message=render_template(
            payload.template,
            {
                "workflow.name": "Example workflow",
                "workflow.run_id": "preview",
                "job.name": "Example job",
                "record.title": "Example record",
                "record.source_url": "https://example.com/",
                "change.field": "price",
                "change.previous_value": "100",
                "change.current_value": "85",
                "change.percentage": "-15",
                "change.detected_at": utc_now().isoformat(),
            },
        )
    )


@router.post("/notification-channels/{channel_id}/test", status_code=202)
async def test_channel(
    channel_id: UUID, request: Request, actor: CurrentActor, session: Session
) -> Delivery:
    settings = settings_for(request)
    channel = await get_channel(session, actor.user.id, channel_id)
    if channel.channel_type != "in_app" and settings.broker_url is None:
        raise ResourceConflictError("external notifications require a task broker")
    try:
        delivery = await make_delivery(
            session, settings, actor.user.id, channel_id, "CrawlMind test notification"
        )
    except WorkflowFailure as exc:
        raise ResourceConflictError(exc.code) from exc
    result = Delivery.model_validate(delivery)
    await session.commit()
    return result


@router.get("/notifications")
@router.get("/notification-deliveries")
async def delivery_history(
    actor: CurrentActor,
    session: Session,
    request: Request,
    offset: Offset = 0,
    limit: Limit = 25,
    status: str | None = None,
    channel_id: UUID | None = None,
    job_id: UUID | None = None,
) -> list[Delivery]:
    query = select(NotificationDelivery).where(NotificationDelivery.owner_id == actor.user.id)
    if request.url.path.endswith("/notifications"):
        query = query.where(NotificationDelivery.provider == "in_app")
    if status:
        query = query.where(NotificationDelivery.status == status)
    if channel_id:
        query = query.where(NotificationDelivery.channel_id == channel_id)
    if job_id:
        await assert_owner(session, owned_jobs(actor.user.id).where(ScrapingJob.id == job_id))
        query = query.where(NotificationDelivery.job_id == job_id)
    rows = await session.scalars(
        query.order_by(NotificationDelivery.created_at.desc(), NotificationDelivery.id)
        .offset(offset)
        .limit(limit)
    )
    return [Delivery.model_validate(row) for row in rows]
