"""Concurrent-safe transactional outbox dispatcher."""

import asyncio
from collections.abc import Callable
from datetime import timedelta
from typing import Any
from uuid import UUID

from celery import Celery  # type: ignore[import-untyped]
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from crawlmind.ai.operations import terminal
from crawlmind.ai.provider import AIError
from crawlmind.config import Settings
from crawlmind.database.models import (
    AIOperation,
    OutboxStatus,
    RunStatus,
    ScrapingJobVersion,
    ScrapingRun,
    TaskOutbox,
    utc_now,
)


class OutboxDispatcher:
    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        celery: Celery,
        settings: Settings,
        *,
        publish: Callable[[TaskOutbox], Any] | None = None,
    ) -> None:
        self._sessions = sessions
        self._celery = celery
        self._settings = settings
        self._publish = publish

    async def _claim(self) -> list[UUID]:
        now = utc_now()
        stale = now - timedelta(seconds=self._settings.lease_duration_seconds)
        async with self._sessions() as session:
            events = list(
                (
                    await session.scalars(
                        select(TaskOutbox)
                        .where(
                            TaskOutbox.available_at <= now,
                            (
                                (TaskOutbox.status == OutboxStatus.PENDING.value)
                                | (
                                    (TaskOutbox.status == OutboxStatus.PUBLISHING.value)
                                    & (TaskOutbox.claimed_at < stale)
                                )
                            ),
                            TaskOutbox.publish_attempts
                            < self._settings.outbox_publication_retry_limit,
                        )
                        .order_by(TaskOutbox.available_at, TaskOutbox.created_at)
                        .limit(self._settings.outbox_batch_size)
                        .with_for_update(skip_locked=True)
                    )
                ).all()
            )
            for event in events:
                event.status = OutboxStatus.PUBLISHING.value
                event.claimed_at = now
                event.publish_attempts += 1
                event.updated_at = now
            await session.commit()
            return [event.id for event in events]

    def _publish_event(self, event: TaskOutbox, queue: str) -> None:
        if self._publish is not None:
            self._publish(event)
            return
        if event.workflow_node_run_id is not None:
            task = "crawlmind.execute_workflow_node"
        elif event.notification_delivery_id is not None:
            task = "crawlmind.deliver_notification"
        elif event.recovery_attempt_id is not None:
            task = "crawlmind.execute_recovery"
        elif event.ai_operation_id is not None:
            task = "crawlmind.execute_ai"
        else:
            task = "crawlmind.execute_run"
        self._celery.send_task(
            task,
            kwargs=event.payload,
            task_id=str(event.id),
            queue=queue,
            retry=False,
        )

    async def dispatch_once(self) -> int:
        event_ids = await self._claim()
        published = 0
        for event_id in event_ids:
            async with self._sessions() as session:
                event = await session.get(TaskOutbox, event_id)
                if event is None or event.status != OutboxStatus.PUBLISHING.value:
                    continue
                queue = "ai" if event.ai_operation_id is not None else "scraping"
                if (
                    event.recovery_attempt_id is not None
                    and event.event_type == "execute_recovery_ai"
                ):
                    queue = "ai"
                if event.run_id is not None:
                    version = await session.scalar(
                        select(ScrapingJobVersion)
                        .join(ScrapingRun, ScrapingRun.job_version_id == ScrapingJobVersion.id)
                        .where(ScrapingRun.id == event.run_id)
                    )
                    if version and version.configuration.get("extraction_strategy") in {
                        "ai",
                        "hybrid",
                    }:
                        queue = "ai"
                try:
                    await asyncio.to_thread(self._publish_event, event, queue)
                except Exception as exc:
                    delay = min(300, 2 ** min(event.publish_attempts, 8))
                    event.status = (
                        OutboxStatus.FAILED.value
                        if event.publish_attempts >= self._settings.outbox_publication_retry_limit
                        else OutboxStatus.PENDING.value
                    )
                    event.available_at = utc_now() + timedelta(seconds=delay)
                    event.last_error = f"publication failed with {type(exc).__name__}"[:500]
                    event.updated_at = utc_now()
                    if (
                        event.status == OutboxStatus.FAILED.value
                        and event.ai_operation_id is not None
                    ):
                        operation = await session.get(
                            AIOperation, event.ai_operation_id, with_for_update=True
                        )
                        if (
                            operation is not None
                            and operation.status == "queued"
                            and operation.generation == event.payload.get("generation")
                        ):
                            terminal(
                                operation,
                                "failed",
                                AIError(
                                    "ai_delivery_failed", "AI task publication exhausted retries"
                                ),
                            )
                    await session.commit()
                    continue
                event.status = OutboxStatus.PUBLISHED.value
                event.published_at = utc_now()
                event.claimed_at = None
                event.last_error = None
                event.updated_at = utc_now()
                run = (
                    await session.scalar(
                        select(ScrapingRun).where(ScrapingRun.id == event.run_id).with_for_update()
                    )
                    if event.run_id is not None
                    else None
                )
                if run is not None and run.status in {
                    RunStatus.PENDING.value,
                    RunStatus.RETRYING.value,
                }:
                    run.status = RunStatus.QUEUED.value
                    run.queued_at = utc_now()
                    run.updated_at = utc_now()
                await session.commit()
                published += 1
        return published

    async def run_forever(self) -> None:
        while True:
            await self.dispatch_once()
            await asyncio.sleep(self._settings.outbox_polling_interval_seconds)
