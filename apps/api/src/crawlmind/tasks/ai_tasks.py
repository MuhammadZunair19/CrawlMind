"""Dedicated AI queue consumer with process-local async resources."""

import asyncio
from uuid import UUID

from crawlmind.ai.operations import OperationService
from crawlmind.config import get_settings
from crawlmind.database import Database
from crawlmind.tasks.celery_app import celery_app


async def _execute(operation_id: UUID, generation: int) -> None:
    settings = get_settings()
    database = Database(settings)
    try:
        service = OperationService(database.require_session_factory(), settings)
        await service.execute(operation_id, generation)
    finally:
        await database.dispose()


@celery_app.task(name="crawlmind.execute_ai")  # type: ignore[misc]
def execute_ai(operation_id: str, generation: int) -> None:
    asyncio.run(_execute(UUID(operation_id), generation))
