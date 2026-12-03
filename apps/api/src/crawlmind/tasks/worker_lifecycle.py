"""Persistent per-worker registration without sharing async engines across forks."""

import asyncio
import logging
import os
import socket
import time
from typing import Any

from celery import signals  # type: ignore[import-untyped]
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from crawlmind import __version__
from crawlmind.config import Settings, get_settings
from crawlmind.database import Database
from crawlmind.database.models import WorkerHeartbeat, utc_now

logger = logging.getLogger(__name__)
_last_signal_touch = 0.0


def current_worker_id(explicit: str | None = None) -> str:
    if explicit:
        return explicit[:200]
    role = os.getenv("CELERY_WORKER_NAME")
    hostname = socket.gethostname()
    return (f"{role}@{hostname}" if role else hostname)[:200]


async def touch_worker(
    session: AsyncSession,
    settings: Settings,
    *,
    worker_id: str,
    status: str = "online",
) -> None:
    now = utc_now()
    queues = [queue.strip() for queue in settings.worker_queues.split(",") if queue.strip()]
    await session.execute(
        insert(WorkerHeartbeat)
        .values(
            worker_id=worker_id,
            hostname=socket.gethostname()[:255],
            queues=queues,
            concurrency=settings.worker_concurrency,
            started_at=now,
            last_seen_at=now,
            status=status,
            software_version=__version__,
        )
        .on_conflict_do_update(
            index_elements=[WorkerHeartbeat.worker_id],
            set_={
                "last_seen_at": now,
                "status": status,
                "concurrency": settings.worker_concurrency,
                "queues": queues,
                "software_version": __version__,
            },
        )
    )


def _signal_worker_id(sender: Any) -> str:
    """Extract the Celery node name from the different worker signal senders."""
    for owner in (sender, getattr(sender, "consumer", None), getattr(sender, "eventer", None)):
        hostname = getattr(owner, "hostname", None)
        if isinstance(hostname, str) and hostname:
            return current_worker_id(hostname)
    return current_worker_id()


async def _persist_signal_heartbeat(worker_id: str, status: str) -> None:
    settings = get_settings()
    database = Database(settings)
    try:
        sessions = database.require_session_factory()
        async with sessions() as session:
            await touch_worker(session, settings, worker_id=worker_id, status=status)
            await session.commit()
    finally:
        await database.dispose()


def _record_signal_heartbeat(sender: Any, *, status: str, force: bool = False) -> None:
    """Persist from the Celery main process using a fresh, short-lived async engine."""
    global _last_signal_touch
    settings = get_settings()
    now = time.monotonic()
    if not force and now - _last_signal_touch < settings.heartbeat_interval_seconds:
        return
    try:
        asyncio.run(_persist_signal_heartbeat(_signal_worker_id(sender), status))
    except Exception:
        # A transient database outage must not terminate an otherwise healthy worker.
        logger.warning("worker heartbeat persistence failed", extra={"error_code": "heartbeat_io"})
    else:
        _last_signal_touch = now


@signals.worker_ready.connect(weak=False)  # type: ignore[misc]
def register_ready_worker(sender: Any = None, **_: Any) -> None:
    _record_signal_heartbeat(sender, status="online", force=True)


@signals.heartbeat_sent.connect(weak=False)  # type: ignore[misc]
def persist_worker_heartbeat(sender: Any = None, **_: Any) -> None:
    _record_signal_heartbeat(sender, status="online")


@signals.worker_shutdown.connect(weak=False)  # type: ignore[misc]
def register_stopped_worker(sender: Any = None, **_: Any) -> None:
    _record_signal_heartbeat(sender, status="offline", force=True)
