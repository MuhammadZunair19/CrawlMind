"""Celery entry points with opaque identifiers and generation fences."""

import asyncio
from uuid import UUID

from crawlmind.config import get_settings
from crawlmind.database import Database
from crawlmind.tasks.celery_app import celery_app
from crawlmind.workflows.engine import WorkflowEngine
from crawlmind.workflows.notifications import DeliveryService


async def _execute(target: UUID, generation: int, *, notification: bool) -> None:
    settings = get_settings()
    database = Database(settings)
    try:
        sessions = database.require_session_factory()
        if notification:
            await DeliveryService(sessions, settings).execute(target, generation)
        else:
            await WorkflowEngine(sessions, settings).execute(target, generation)
    finally:
        await database.dispose()


@celery_app.task(name="crawlmind.execute_workflow_node")  # type: ignore[misc]
def execute_workflow_node(node_id: str, generation: int) -> None:
    asyncio.run(_execute(UUID(node_id), generation, notification=False))


@celery_app.task(name="crawlmind.deliver_notification")  # type: ignore[misc]
def deliver_notification(delivery_id: str, generation: int) -> None:
    asyncio.run(_execute(UUID(delivery_id), generation, notification=True))
