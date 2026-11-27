"""Celery bridge with one event loop and database engine per task invocation."""

import asyncio
from uuid import UUID

from celery import Task  # type: ignore[import-untyped]

from crawlmind.config import get_settings
from crawlmind.database import Database
from crawlmind.jobs.execution import ManualExecutionService, production_scraper_context_factory
from crawlmind.recovery.service import RecoveryService
from crawlmind.tasks.celery_app import celery_app
from crawlmind.tasks.worker_lifecycle import current_worker_id, touch_worker


async def _execute(run_id: UUID, task_id: str, worker_id: str) -> None:
    settings = get_settings()
    database = Database(settings)
    try:
        sessions = database.require_session_factory()
        async with sessions() as session:
            await touch_worker(session, settings, worker_id=worker_id)
            await session.commit()
        await ManualExecutionService(
            sessions, settings, production_scraper_context_factory(settings)
        ).execute_distributed(run_id, task_id=task_id, worker_id=worker_id)
        await RecoveryService(sessions, settings).finish_verification(run_id)
    finally:
        await database.dispose()


@celery_app.task(bind=True, name="crawlmind.execute_run", acks_late=True)  # type: ignore[misc]
def execute_run(self: Task, run_id: str) -> None:
    task_id = str(self.request.id)
    worker_id = current_worker_id(getattr(self.request, "hostname", None))
    asyncio.run(_execute(UUID(run_id), task_id, worker_id))
