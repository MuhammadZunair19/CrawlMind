"""Small periodic maintenance tasks routed separately from scraping."""

import asyncio

from crawlmind.ai.operations import OperationService
from crawlmind.auth.service import prune_security_history
from crawlmind.config import get_settings
from crawlmind.database import Database
from crawlmind.execution.recovery import reconcile_expired_leases
from crawlmind.recovery.service import RecoveryService
from crawlmind.scheduling.service import ScheduleDispatcher
from crawlmind.tasks.celery_app import celery_app
from crawlmind.tasks.worker_lifecycle import current_worker_id, touch_worker
from crawlmind.workflows.engine import WorkflowEngine
from crawlmind.workflows.notifications import DeliveryService
from crawlmind.workflows.schedules import dispatch_due as dispatch_due_workflows


async def _with_database(operation: str) -> None:
    settings = get_settings()
    database = Database(settings)
    try:
        sessions = database.require_session_factory()
        if operation == "schedules":
            await ScheduleDispatcher(sessions, settings).dispatch_due()
            await dispatch_due_workflows(sessions, settings)
            await WorkflowEngine(sessions, settings).reconcile()
        elif operation == "reconcile":
            await reconcile_expired_leases(sessions, settings)
            await OperationService(sessions, settings).reconcile()
            await RecoveryService(sessions, settings).reconcile()
            await DeliveryService(sessions, settings).reconcile()
            await WorkflowEngine(sessions, settings).purge()
            async with sessions() as session:
                await prune_security_history(session, settings)
        elif operation == "heartbeat":
            async with sessions() as session:
                await touch_worker(session, settings, worker_id=current_worker_id())
                await session.commit()
    finally:
        await database.dispose()


@celery_app.task(name="crawlmind.dispatch_schedules")  # type: ignore[misc]
def dispatch_schedules() -> None:
    asyncio.run(_with_database("schedules"))


@celery_app.task(name="crawlmind.reconcile_automation")  # type: ignore[misc]
def reconcile_automation() -> None:
    asyncio.run(_with_database("reconcile"))


@celery_app.task(name="crawlmind.worker_heartbeat")  # type: ignore[misc]
def worker_heartbeat() -> None:
    asyncio.run(_with_database("heartbeat"))
