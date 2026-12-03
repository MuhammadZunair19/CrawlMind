"""JSON-only Celery application using Valkey's Redis-compatible transport."""

import logging
from contextlib import suppress
from contextvars import ContextVar, Token
from time import monotonic
from uuid import UUID

from celery import Celery, signals  # type: ignore[import-untyped]

from crawlmind.config import get_settings
from crawlmind.logging import configure_logging, correlation_id, suppress_http_request_logging

suppress_http_request_logging()
settings = get_settings()
logger = logging.getLogger("crawlmind.tasks")
_task_context: ContextVar[tuple[Token[str], float] | None] = ContextVar(
    "crawlmind_task_context", default=None
)
_identifier_fields = {
    "crawlmind.execute_run": "run_id",
    "crawlmind.execute_workflow_node": "node_run_id",
    "crawlmind.execute_recovery": "recovery_attempt_id",
    "crawlmind.execute_ai": "operation_id",
    "crawlmind.deliver_notification": "delivery_id",
}


def _configure_celery_logging(**_kwargs: object) -> None:
    configure_logging(settings.log_level)


def _task_started(task_id: str, **_kwargs: object) -> None:
    try:
        identifier = str(UUID(task_id))
    except (ValueError, TypeError):
        identifier = "-"
    _task_context.set((correlation_id.set(identifier), monotonic()))


def _task_finished(sender: object, state: str, args: tuple[object, ...], **_kwargs: object) -> None:
    context = _task_context.get()
    if context is None:
        return
    token, started = context
    try:
        name = getattr(sender, "name", "")
        details: dict[str, object] = {
            "task": name,
            "state": state,
            "duration_ms": round((monotonic() - started) * 1000, 1),
        }
        field = _identifier_fields.get(name)
        if field and args:
            with suppress(ValueError):
                details[field] = str(UUID(str(args[0])))
        logger.info("task finished", extra=details)
    finally:
        correlation_id.reset(token)
        _task_context.set(None)


signals.setup_logging.connect(_configure_celery_logging, weak=False)
signals.task_prerun.connect(_task_started, weak=False)
signals.task_postrun.connect(_task_finished, weak=False)

broker_url = (
    settings.broker_url.get_secret_value()
    if settings.broker_url is not None
    else "redis://127.0.0.1:6379/0"
)

celery_app = Celery(
    "crawlmind",
    broker=broker_url,
    include=[
        "crawlmind.tasks.execution_tasks",
        "crawlmind.tasks.ai_tasks",
        "crawlmind.tasks.maintenance_tasks",
        "crawlmind.tasks.recovery_tasks",
        "crawlmind.tasks.workflow_tasks",
    ],
)
celery_app.conf.update(
    accept_content=["json"],
    task_serializer="json",
    event_serializer="json",
    result_serializer="json",
    result_backend=None,
    task_ignore_result=True,
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=settings.worker_prefetch_multiplier,
    worker_concurrency=settings.worker_concurrency,
    task_soft_time_limit=settings.task_soft_time_limit_seconds,
    task_time_limit=settings.task_time_limit_seconds,
    broker_connection_retry_on_startup=True,
    broker_transport_options={
        "visibility_timeout": settings.broker_visibility_timeout_seconds,
    },
    task_routes={
        "crawlmind.execute_run": {"queue": "scraping"},
        "crawlmind.execute_recovery": {"queue": "scraping"},
        "crawlmind.execute_ai": {"queue": "ai"},
        "crawlmind.execute_workflow_node": {"queue": "scraping"},
        "crawlmind.deliver_notification": {"queue": "scraping"},
        "crawlmind.*maintenance*": {"queue": "maintenance"},
        "crawlmind.dispatch_schedules": {"queue": "maintenance"},
        "crawlmind.reconcile_automation": {"queue": "maintenance"},
        "crawlmind.worker_heartbeat": {"queue": "maintenance"},
    },
    beat_schedule={
        "dispatch-database-schedules": {
            "task": "crawlmind.dispatch_schedules",
            "schedule": settings.schedule_polling_interval_seconds,
        },
        "reconcile-automation": {
            "task": "crawlmind.reconcile_automation",
            "schedule": settings.stale_reconciliation_interval_seconds,
        },
        "worker-heartbeat": {
            "task": "crawlmind.worker_heartbeat",
            "schedule": settings.heartbeat_interval_seconds,
        },
    },
    timezone="UTC",
    enable_utc=True,
)
