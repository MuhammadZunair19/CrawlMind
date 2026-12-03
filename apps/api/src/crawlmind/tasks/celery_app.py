"""JSON-only Celery application using Valkey's Redis-compatible transport."""

from celery import Celery  # type: ignore[import-untyped]

from crawlmind.config import get_settings
from crawlmind.logging import suppress_http_request_logging

suppress_http_request_logging()
settings = get_settings()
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
