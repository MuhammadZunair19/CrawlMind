"""Persistent worker state and bounded queue metrics."""

import time
from datetime import timedelta
from hashlib import sha256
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

_queue_cache: dict[bytes, tuple[float, dict[str, Any]]] = {}


async def queue_snapshot(settings: Settings) -> dict[str, Any]:
    now = time.monotonic()
    if settings.broker_url is None:
        return {"state": "unavailable", "queues": None, "reason": "broker not configured"}
    url = settings.broker_url.get_secret_value()
    key = sha256(url.encode()).digest()
    cached = _queue_cache.get(key)
    if cached is not None and now - cached[0] < 5:
        return cached[1]
    client = Redis.from_url(url, socket_timeout=2, socket_connect_timeout=2)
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
    _queue_cache.pop(key, None)
    if len(_queue_cache) >= 16:
        _queue_cache.pop(next(iter(_queue_cache)))
    _queue_cache[key] = (time.monotonic(), result)
    return result


class MonitoringService:
    def __init__(self, session: AsyncSession, settings: Settings) -> None:
        self._session = session
        self._settings = settings

    async def workers(self, worker_id: str | None = None) -> list[dict[str, Any]]:
        active = select(ExecutionAttempt.worker_id, func.count().label("total")).where(
            ExecutionAttempt.status == "running"
        )
        if worker_id is not None:
            active = active.where(ExecutionAttempt.worker_id == worker_id)
        counts = active.group_by(ExecutionAttempt.worker_id).subquery()
        query = select(WorkerHeartbeat, func.coalesce(counts.c.total, 0)).outerjoin(
            counts, counts.c.worker_id == WorkerHeartbeat.worker_id
        )
        if worker_id is not None:
            query = query.where(WorkerHeartbeat.worker_id == worker_id)
        else:
            query = query.order_by(WorkerHeartbeat.worker_id).limit(500)
        cutoff = utc_now() - timedelta(seconds=self._settings.worker_offline_after_seconds)
        response = []
        for worker, active_attempts in await self._session.execute(query):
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
                    "active_attempts": active_attempts,
                }
            )
        return response

    async def worker(self, worker_id: str) -> dict[str, Any] | None:
        workers = await self.workers(worker_id)
        return workers[0] if workers else None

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
        cutoff = utc_now() - timedelta(seconds=self._settings.worker_offline_after_seconds)
        workers_online, workers_known = (
            await self._session.execute(
                select(
                    func.count().filter(
                        WorkerHeartbeat.status == "online", WorkerHeartbeat.last_seen_at >= cutoff
                    ),
                    func.count(),
                ).select_from(WorkerHeartbeat)
            )
        ).one()
        return {
            "runs": counts,
            "oldest_unpublished_event_at": oldest,
            "workers_online": workers_online,
            "workers_known": workers_known,
            "queue_metrics": await queue_snapshot(self._settings),
            "schedule_dispatcher": {
                "state": "configured",
                "poll_seconds": self._settings.schedule_polling_interval_seconds,
            },
        }
