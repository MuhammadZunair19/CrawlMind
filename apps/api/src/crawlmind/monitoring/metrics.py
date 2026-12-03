"""Private Prometheus instrumentation for the API and persisted execution state."""

import asyncio
from datetime import datetime, timedelta
from time import monotonic
from typing import Any, get_args

from prometheus_client import (
    CONTENT_TYPE_LATEST,
    CollectorRegistry,
    Counter,
    Gauge,
    GCCollector,
    Histogram,
    PlatformCollector,
    ProcessCollector,
    generate_latest,
)
from sqlalchemy import Float, case, cast, extract, func, select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql import Select

from crawlmind.ai.provider import AIError
from crawlmind.api.ai import inspect_model
from crawlmind.config import Settings
from crawlmind.database import Database
from crawlmind.database.models import (
    AIOperation,
    DeadLetterTask,
    ExecutionAttempt,
    RecoveryAttempt,
    RecoveryCandidate,
    Schedule,
    ScheduleOccurrence,
    ScrapingRun,
    TaskOutbox,
    WorkerHeartbeat,
    utc_now,
)
from crawlmind.database.workflows import (
    ChangeEvent,
    NotificationDelivery,
    Workflow,
    WorkflowNodeRun,
    WorkflowOccurrence,
    WorkflowRun,
)
from crawlmind.monitoring.service import queue_snapshot
from crawlmind.workflows.schemas import ChannelType, NodeType

_STATUSES = frozenset(
    {
        "pending",
        "queued",
        "running",
        "retrying",
        "waiting",
        "waiting_child",
        "succeeded",
        "partial",
        "partially_succeeded",
        "failed",
        "cancelled",
        "skipped",
        "ai_queued",
        "approval_queued",
        "analyzing",
        "verifying",
        "recovered",
        "rolled_back",
        "rejected",
        "delivered",
        "sending",
        "unknown",
        "outcome_unknown",
        "awaiting_approval",
        "indeterminate",
    }
)


def _label(value: Any, allowed: frozenset[str]) -> str:
    return str(value) if value in allowed else "other"


class ApplicationMetrics:
    def __init__(self, database: Database, settings: Settings) -> None:
        self._database = database
        self._settings = settings
        self._lock = asyncio.Lock()
        self._cached_at = float("-inf")
        self._snapshot = b""
        self.registry = CollectorRegistry()
        ProcessCollector(registry=self.registry)
        PlatformCollector(registry=self.registry)
        GCCollector(registry=self.registry)
        self.requests = Counter(
            "crawlmind_api_requests_total",
            "Completed API requests.",
            ("method", "route", "status"),
            registry=self.registry,
        )
        self.duration = Histogram(
            "crawlmind_api_request_duration_seconds",
            "Time to produce the API response headers.",
            ("method", "route"),
            buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 15, 60),
            registry=self.registry,
        )
        self.active = Gauge(
            "crawlmind_api_active_requests", "Active API requests.", registry=self.registry
        )

    async def render(self) -> tuple[bytes, str]:
        async with self._lock:
            if monotonic() - self._cached_at >= 10:
                registry = CollectorRegistry()
                await asyncio.gather(
                    self._collect_database(registry),
                    self._collect_broker(registry),
                    self._collect_model(registry),
                )
                self._snapshot = generate_latest(registry)
                self._cached_at = monotonic()
        return generate_latest(self.registry) + self._snapshot, CONTENT_TYPE_LATEST

    async def _collect_database(self, registry: CollectorRegistry) -> None:
        available = Gauge(
            "crawlmind_database_up", "Database metrics query succeeded.", registry=registry
        )
        try:
            async with (
                asyncio.timeout(3),
                self._database.require_session_factory()() as session,
            ):
                if session.bind is not None and session.bind.dialect.name == "postgresql":
                    await session.execute(text("SET LOCAL statement_timeout = '2500ms'"))
                rows = await _snapshot(session, self._settings)
        except (SQLAlchemyError, TimeoutError, RuntimeError):
            available.set(0)
            return
        available.set(1)
        for name, description, value in rows.totals:
            Gauge(f"crawlmind_{name}", description, registry=registry).set(value)
        for name, description, labels, values in rows.series:
            gauge = Gauge(f"crawlmind_{name}", description, labels, registry=registry)
            for keys, value in values.items():
                gauge.labels(*keys).set(value)

    async def _collect_broker(self, registry: CollectorRegistry) -> None:
        available = Gauge(
            "crawlmind_broker_up", "Valkey queue inspection succeeded.", registry=registry
        )
        try:
            async with asyncio.timeout(3):
                state = await queue_snapshot(self._settings)
        except TimeoutError:
            available.set(0)
            return
        available.set(state["state"] == "known")
        if state["state"] == "known":
            depth = Gauge(
                "crawlmind_queue_backlog",
                "Ready messages in Valkey.",
                ("queue",),
                registry=registry,
            )
            for queue in ("scraping", "maintenance", "ai"):
                depth.labels(queue).set(state["queues"][queue])

    async def _collect_model(self, registry: CollectorRegistry) -> None:
        state = Gauge(
            "crawlmind_model_available",
            "Selected local Ollama model is installed and reachable.",
            registry=registry,
        )
        if not self._settings.ai_enabled:
            registry.unregister(state)
            return
        try:
            async with asyncio.timeout(3):
                await inspect_model(self._settings)
        except (AIError, TimeoutError):
            state.set(0)
        else:
            state.set(1)


class Snapshot:
    def __init__(self) -> None:
        self.totals: list[tuple[str, str, float]] = []
        self.series: list[tuple[str, str, tuple[str, ...], dict[tuple[str, ...], float]]] = []

    def add(self, name: str, help_text: str, value: Any) -> None:
        self.totals.append((name, help_text, float(value or 0)))

    async def grouped(
        self,
        session: AsyncSession,
        name: str,
        help_text: str,
        query: Select[Any],
        labels: dict[str, frozenset[str]],
    ) -> None:
        values: dict[tuple[str, ...], float] = {}
        for row in await session.execute(query):
            keys = tuple(
                _label(value, allowed)
                for value, allowed in zip(row[:-1], labels.values(), strict=True)
            )
            values[keys] = values.get(keys, 0) + float(row[-1] or 0)
        self.series.append((name, help_text, tuple(labels), values))


async def _snapshot(session: AsyncSession, settings: Settings) -> Snapshot:
    snapshot = Snapshot()
    now = utc_now()
    cutoff = now - timedelta(hours=1)
    runs = ScrapingRun
    workers = WorkerHeartbeat
    attempts = ExecutionAttempt
    outbox = TaskOutbox
    pending = outbox.status.in_(("pending", "publishing"))
    online = workers.last_seen_at >= now - timedelta(seconds=settings.worker_offline_after_seconds)
    outbox_count, oldest = (
        await session.execute(select(func.count(), func.min(outbox.created_at)).where(pending))
    ).one()
    snapshot.add("outbox_backlog", "Unpublished outbox tasks.", outbox_count)
    snapshot.add(
        "outbox_oldest_seconds",
        "Age of the oldest unpublished task.",
        max(0, (now - oldest).total_seconds()) if oldest else 0,
    )
    worker_counts: dict[tuple[str, ...], float] = {}
    for queue in ("scraping", "maintenance", "ai"):
        count = await session.scalar(
            select(func.count())
            .select_from(workers)
            .where(workers.status == "online", online, workers.queues.contains([queue]))
        )
        worker_counts[(queue,)] = count or 0
    snapshot.series.append(
        ("workers_online", "Fresh worker heartbeats by queue.", ("queue",), worker_counts)
    )
    active, expired = (
        await session.execute(
            select(
                func.count().filter(attempts.lease_expires_at > now),
                func.count().filter(attempts.lease_expires_at <= now),
            ).where(attempts.status == "running")
        )
    ).one()
    snapshot.add("leases_active", "Current scraping attempt leases.", active)
    snapshot.add("leases_expired", "Running scraping attempts already past the lease.", expired)
    snapshot.add(
        "dead_letters_open",
        "Open scraping dead letters.",
        await session.scalar(
            select(func.count()).select_from(DeadLetterTask).where(DeadLetterTask.status == "open")
        ),
    )
    due = (
        select(Schedule.next_run_at.label("due_at"))
        .where(
            Schedule.enabled.is_(True), Schedule.archived_at.is_(None), Schedule.next_run_at <= now
        )
        .union_all(
            select(Workflow.next_run_at).where(
                Workflow.enabled.is_(True),
                Workflow.archived_at.is_(None),
                Workflow.next_run_at <= now,
            )
        )
        .subquery()
    )
    first_due = await session.scalar(select(func.min(due.c.due_at)))
    snapshot.add(
        "scheduler_overdue_seconds",
        "Age of the oldest currently due job or workflow schedule.",
        (now - first_due).total_seconds() if first_due else 0,
    )
    for kind, occurrence in (("jobs", ScheduleOccurrence), ("workflows", WorkflowOccurrence)):
        delay = extract("epoch", occurrence.created_at - occurrence.scheduled_for)
        snapshot.add(
            f"{kind}_mean_schedule_dispatch_delay_seconds",
            "Mean delay for scheduled runs dispatched in the last hour.",
            await session.scalar(
                select(func.avg(delay)).where(
                    occurrence.created_at >= cutoff, occurrence.run_id.is_not(None)
                )
            ),
        )
    values = (
        await session.execute(
            select(
                func.count().filter(runs.started_at >= cutoff),
                func.count().filter(runs.finished_at >= cutoff),
                func.sum(runs.pages_processed).filter(runs.finished_at >= cutoff),
                func.sum(runs.records_extracted).filter(runs.finished_at >= cutoff),
                func.sum(runs.duplicates_skipped).filter(runs.finished_at >= cutoff),
                func.sum(runs.http_pages).filter(runs.finished_at >= cutoff),
                func.sum(runs.browser_pages).filter(runs.finished_at >= cutoff),
                func.sum(runs.retry_count),
            ).where(runs.created_at >= cutoff)
        )
    ).one()
    for suffix, help_text, value in zip(
        (
            "started",
            "finished",
            "pages",
            "records",
            "duplicates",
            "http_pages",
            "browser_pages",
            "retries",
        ),
        (
            "Started runs created",
            "Completed runs created",
            "Pages in completed runs created",
            "Extracted records in completed runs created",
            "Skipped duplicates in completed runs created",
            "HTTP pages in completed runs with recorded engines created",
            "Browser pages in completed runs with recorded engines created",
            "Retries recorded for runs created",
        ),
        values,
        strict=True,
    ):
        snapshot.add(f"scraping_{suffix}_last_hour", f"{help_text} in the last hour.", value)
    for suffix, origin, end in (
        ("queue_wait", runs.queued_at, runs.started_at),
        ("cancellation", runs.cancellation_requested_at, runs.finished_at),
    ):
        value = await session.scalar(
            select(func.avg(extract("epoch", end - origin))).where(end >= cutoff)
        )
        if value is not None:
            snapshot.add(
                f"scraping_mean_{suffix}_seconds",
                f"Mean scraping {suffix} over the last hour.",
                value,
            )
    await _execution_series(session, snapshot, cutoff)
    return snapshot


async def _execution_series(session: AsyncSession, snapshot: Snapshot, cutoff: datetime) -> None:
    ai = AIOperation
    recovery = RecoveryAttempt
    nodes = WorkflowNodeRun
    deliveries = NotificationDelivery
    status = {"status": _STATUSES}
    for name, model in (("scraping", ScrapingRun), ("workflow", WorkflowRun)):
        await snapshot.grouped(
            session,
            f"{name}_runs_last_hour",
            f"{name.title()} runs created in the last hour.",
            select(model.status, func.count())
            .where(model.created_at >= cutoff)
            .group_by(model.status),
            status,
        )
        duration = extract("epoch", model.finished_at - model.started_at)
        snapshot.add(
            f"{name}_mean_duration_seconds",
            f"Mean duration of {name} runs finished in the last hour.",
            await session.scalar(select(func.avg(duration)).where(model.finished_at >= cutoff)),
        )
    await snapshot.grouped(
        session,
        "ai_operations_last_hour",
        "AI operations created in the last hour.",
        select(ai.operation_type, ai.status, func.count())
        .where(ai.created_at >= cutoff)
        .group_by(ai.operation_type, ai.status),
        {
            "operation": frozenset(("schema", "selectors", "extract", "embedding", "job_extract")),
            **status,
        },
    )
    await snapshot.grouped(
        session,
        "ai_mean_duration_seconds",
        "Mean AI operation duration for the last hour.",
        select(ai.operation_type, func.avg(ai.duration_ms) / 1000)
        .where(ai.finished_at >= cutoff)
        .group_by(ai.operation_type),
        {"operation": frozenset(("schema", "selectors", "extract", "embedding", "job_extract"))},
    )
    for key, json_value in (
        ("input_tokens", ai.usage["input_tokens"].astext),
        ("output_tokens", ai.usage["output_tokens"].astext),
        ("inference_milliseconds", ai.usage["inference_ms"].astext),
        ("evidence_rejections", ai.validation["rejected"].astext),
    ):
        total = await session.scalar(
            select(
                func.sum(case((json_value.op("~")(r"^[0-9]{1,12}$"), cast(json_value, Float))))
            ).where(ai.finished_at >= cutoff)
        )
        if total is not None:
            snapshot.add(f"ai_{key}_last_hour", f"Reported AI {key} in the last hour.", total)
    error_codes = frozenset(
        {
            "ai_response_invalid",
            "ai_response_incomplete",
            "ai_schema_invalid",
            "ai_required_fields_missing",
            "ai_model_unavailable",
            "ai_unavailable",
            "ai_timeout",
            "ai_provider_rejected",
            "ai_model_unsupported",
            "ai_disabled",
            "invalid_schema",
        }
    )
    await snapshot.grouped(
        session,
        "ai_failures_last_hour",
        "Failed AI operations by classified error.",
        select(ai.error_code, func.count())
        .where(ai.status == "failed", ai.finished_at >= cutoff)
        .group_by(ai.error_code),
        {"code": error_codes},
    )
    mode = case((recovery.ai_assistance_used.is_(True), "ai"), else_="deterministic")
    await snapshot.grouped(
        session,
        "recovery_attempts_last_hour",
        "Recovery attempts created in the last hour.",
        select(mode, recovery.status, func.count())
        .where(recovery.created_at >= cutoff)
        .group_by(mode, recovery.status),
        {"mode": frozenset(("ai", "deterministic")), **status},
    )
    candidates = RecoveryCandidate
    await snapshot.grouped(
        session,
        "recovery_candidates_last_hour",
        "Stored recovery candidates from the last hour.",
        select(candidates.generation_method, func.count())
        .where(candidates.created_at >= cutoff)
        .group_by(candidates.generation_method),
        {"mode": frozenset(("ai", "deterministic"))},
    )
    for outcome in ("valid", "rejected"):
        field = recovery.summary[f"{outcome}_candidates"].astext
        count = await session.scalar(
            select(func.sum(case((field.op("~")(r"^[0-9]{1,12}$"), cast(field, Float))))).where(
                recovery.updated_at >= cutoff
            )
        )
        if count is not None:
            snapshot.add(
                f"recovery_{outcome}_candidates_last_hour",
                f"{outcome.title()} candidates reported by recently updated attempts.",
                count,
            )
    snapshot.add(
        "recovery_mean_duration_seconds",
        "Mean elapsed time of attempts completed in the last hour.",
        await session.scalar(
            select(func.avg(extract("epoch", recovery.completed_at - recovery.started_at))).where(
                recovery.completed_at >= cutoff
            )
        ),
    )
    await snapshot.grouped(
        session,
        "workflow_nodes_last_hour",
        "Workflow nodes created in the last hour.",
        select(nodes.node_type, nodes.status, func.count())
        .where(nodes.created_at >= cutoff)
        .group_by(nodes.node_type, nodes.status),
        {"node_type": frozenset(get_args(NodeType)), **status},
    )
    await snapshot.grouped(
        session,
        "workflow_node_mean_duration_seconds",
        "Mean node duration for the last hour.",
        select(nodes.node_type, func.avg(extract("epoch", nodes.finished_at - nodes.started_at)))
        .where(nodes.finished_at >= cutoff)
        .group_by(nodes.node_type),
        {"node_type": frozenset(get_args(NodeType))},
    )
    snapshot.add(
        "workflow_node_retries_last_hour",
        "Extra attempts for nodes created in the last hour.",
        await session.scalar(
            select(func.sum(func.greatest(nodes.attempt_count - 1, 0))).where(
                nodes.created_at >= cutoff
            )
        ),
    )
    await snapshot.grouped(
        session,
        "change_events_last_hour",
        "Workflow change events in the last hour.",
        select(ChangeEvent.change_type, func.count())
        .where(ChangeEvent.created_at >= cutoff)
        .group_by(ChangeEvent.change_type),
        {"event": frozenset(("added", "removed", "modified"))},
    )
    await snapshot.grouped(
        session,
        "notification_deliveries_last_hour",
        "Deliveries created in the last hour.",
        select(deliveries.provider, deliveries.status, func.count())
        .where(deliveries.created_at >= cutoff)
        .group_by(deliveries.provider, deliveries.status),
        {"provider": frozenset(get_args(ChannelType)), **status},
    )
