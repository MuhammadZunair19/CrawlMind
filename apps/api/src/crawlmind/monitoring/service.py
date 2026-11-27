"""Persistent worker state and bounded queue metrics."""

import time
from datetime import timedelta
from typing import Any

from redis.asyncio import Redis
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from crawlmind.config import Settings
from crawlmind.database.models import (
    DeadLetterTask,
    ExecutionAttempt,
    OutboxStatus,
    ScrapingRun,
    TaskOutbox,
    WorkerHeartbeat,
    utc_now,
)

_queue_cache: tuple[float, dict[str, Any]] | None = None


async def queue_snapshot(settings: Settings) -> dict[str, Any]:
    global _queue_cache
    now = time.monotonic()
    if _queue_cache is not None and now - _queue_cache[0] < 5:
        return _queue_cache[1]
    result: dict[str, Any]
    if settings.broker_url is None:
        result = {"state": "unavailable", "queues": None, "reason": "broker not configured"}
        _queue_cache = (now, result)
        return result
    client = Redis.from_url(
        settings.broker_url.get_secret_value(), socket_timeout=2, socket_connect_timeout=2
    )
    try:
        pipeline = client.pipeline(transaction=False)
        pipeline.llen("scraping")
        pipeline.llen("maintenance")
        pipeline.llen("ai")
        scraping, maintenance, ai = await pipeline.execute()
        result = {
            "state": "known",
            "queues": {"scraping": int(scraping), "maintenance": int(maintenance), "ai": int(ai)},
            "reason": None,
        }
    except Exception:
        result = {"state": "unavailable", "queues": None, "reason": "broker inspection failed"}
    finally:
        await client.aclose()
    _queue_cache = (now, result)
    return result


class MonitoringService:
    def __init__(self, session: AsyncSession, settings: Settings) -> None:
        self._session = session
        self._settings = settings

    async def workers(self) -> list[dict[str, Any]]:
        workers = list(
            (
                await self._session.scalars(
                    select(WorkerHeartbeat).order_by(WorkerHeartbeat.worker_id)
                )
            ).all()
        )
        cutoff = utc_now() - timedelta(seconds=self._settings.worker_offline_after_seconds)
        response = []
        for worker in workers:
            active = int(
                await self._session.scalar(
                    select(func.count())
                    .select_from(ExecutionAttempt)
                    .where(
                        ExecutionAttempt.worker_id == worker.worker_id,
                        ExecutionAttempt.status == "running",
                    )
                )
                or 0
            )
            response.append(
                {
                    "worker_id": worker.worker_id,
                    "hostname": worker.hostname,
                    "queues": worker.queues,
                    "concurrency": worker.concurrency,
                    "started_at": worker.started_at,
                    "last_seen_at": worker.last_seen_at,
                    "status": "offline" if worker.last_seen_at < cutoff else worker.status,
                    "software_version": worker.software_version,
                    "active_attempts": active,
                }
            )
        return response

    async def worker(self, worker_id: str) -> dict[str, Any] | None:
        return next((item for item in await self.workers() if item["worker_id"] == worker_id), None)

    async def automation(self) -> dict[str, Any]:
        counts: dict[str, int] = {}
        for status in ["pending", "queued", "retrying", "failed"]:
            counts[status] = int(
                await self._session.scalar(
                    select(func.count())
                    .select_from(ScrapingRun)
                    .where(ScrapingRun.status == status)
                )
                or 0
            )
        counts["dead_letters"] = int(
            await self._session.scalar(
                select(func.count())
                .select_from(DeadLetterTask)
                .where(DeadLetterTask.status == "open")
            )
            or 0
        )
        counts["outbox_backlog"] = int(
            await self._session.scalar(
                select(func.count())
                .select_from(TaskOutbox)
                .where(
                    TaskOutbox.status.in_(
                        [OutboxStatus.PENDING.value, OutboxStatus.PUBLISHING.value]
                    )
                )
            )
            or 0
        )
        oldest = await self._session.scalar(
            select(func.min(TaskOutbox.created_at)).where(
                TaskOutbox.status.in_([OutboxStatus.PENDING.value, OutboxStatus.PUBLISHING.value])
            )
        )
        workers = await self.workers()
        return {
            "runs": counts,
            "oldest_unpublished_event_at": oldest,
            "workers_online": sum(1 for worker in workers if worker["status"] == "online"),
            "workers_known": len(workers),
            "queue_metrics": await queue_snapshot(self._settings),
            "schedule_dispatcher": {
                "state": "configured",
                "poll_seconds": self._settings.schedule_polling_interval_seconds,
            },
        }
