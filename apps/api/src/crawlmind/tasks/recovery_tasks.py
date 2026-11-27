"""Celery entry point for fenced recovery work on existing queues."""

import asyncio
from uuid import UUID

from crawlmind.config import get_settings
from crawlmind.database import Database
from crawlmind.recovery.service import RecoveryService
from crawlmind.tasks.celery_app import celery_app


async def _execute(attempt_id: UUID, generation: int) -> None:
    settings = get_settings()
    database = Database(settings)
    try:
        await RecoveryService(database.require_session_factory(), settings).execute(
            attempt_id, generation
        )
    finally:
        await database.dispose()


@celery_app.task(name="crawlmind.execute_recovery", acks_late=True)  # type: ignore[misc]
def execute_recovery(attempt_id: str, generation: int) -> None:
    asyncio.run(_execute(UUID(attempt_id), generation))
