"""Bounded cleanup of expired data with a dry-run operator command."""

import argparse
import asyncio
import json
from datetime import timedelta
from typing import Any

from sqlalchemy import delete, func, null, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute
from sqlalchemy.sql import Select

from crawlmind.config import Settings, get_settings
from crawlmind.database import Database
from crawlmind.database.accounts import RequestBucket, SecurityAudit, UserSession
from crawlmind.database.models import AIOperation, Base, WorkerHeartbeat, utc_now
from crawlmind.database.workflows import (
    NotificationDelivery,
    WorkflowArtifact,
    WorkflowNodeRun,
    WorkflowRun,
)
from crawlmind.workflows.notifications import DELIVERY_DONE

_EXPIRED_MESSAGE = "[Message expired under the retention policy]"


async def _process(
    session: AsyncSession,
    model: type[Base],
    key: InstrumentedAttribute[Any],
    eligible: Select[Any],
    limit: int,
    apply: bool,
    **values: Any,
) -> int:
    batch = eligible.order_by(key).limit(limit)
    if apply:
        batch = batch.with_for_update(of=model, skip_locked=True)
        action = update(model).values(**values) if values else delete(model)
        result = await session.scalars(action.where(key.in_(batch)).returning(key))
        return len(result.all())
    return int(await session.scalar(select(func.count()).select_from(batch.subquery())) or 0)


async def cleanup(
    session: AsyncSession, settings: Settings, *, apply: bool = False
) -> dict[str, int]:
    now = utc_now()
    cutoff = now - timedelta(days=settings.workflow_output_retention_days)
    artifacts = WorkflowArtifact
    nodes = WorkflowNodeRun
    deliveries = NotificationDelivery
    operations = AIOperation
    workers = WorkerHeartbeat
    limit = settings.retention_batch_size
    delivery_cutoff = now - timedelta(days=settings.notification_detail_retention_days)
    ai_cutoff = now - timedelta(days=settings.ai_request_retention_days)
    eligible: tuple[
        tuple[str, type[Base], InstrumentedAttribute[Any], Select[Any], dict[str, Any]], ...
    ] = (
        (
            "expired_sessions",
            UserSession,
            UserSession.id,
            select(UserSession.id).where(UserSession.expires_at < now - timedelta(days=7)),
            {},
        ),
        (
            "expired_rate_limit_buckets",
            RequestBucket,
            RequestBucket.key,
            select(RequestBucket.key).where(RequestBucket.expires_at <= now),
            {},
        ),
        (
            "old_security_audit_events",
            SecurityAudit,
            SecurityAudit.id,
            select(SecurityAudit.id).where(
                SecurityAudit.created_at < now - timedelta(days=settings.auth_audit_retention_days)
            ),
            {},
        ),
        (
            "expired_workflow_artifacts",
            artifacts,
            artifacts.id,
            select(artifacts.id).where(artifacts.expires_at <= now),
            {},
        ),
        (
            "expired_workflow_outputs",
            nodes,
            nodes.id,
            select(nodes.id)
            .join(WorkflowRun)
            .where(WorkflowRun.finished_at <= cutoff, func.jsonb_typeof(nodes.output) != "null"),
            {"output": null()},
        ),
        (
            "old_notification_messages",
            deliveries,
            deliveries.id,
            select(deliveries.id).where(
                deliveries.status.in_(DELIVERY_DONE),
                deliveries.created_at <= delivery_cutoff,
                deliveries.message != _EXPIRED_MESSAGE,
            ),
            {"message": _EXPIRED_MESSAGE},
        ),
        (
            "old_ai_request_payloads",
            operations,
            operations.id,
            select(operations.id).where(
                operations.status.in_(("succeeded", "failed", "cancelled")),
                operations.finished_at <= ai_cutoff,
                func.jsonb_typeof(operations.request_data) != "null",
            ),
            {"request_data": null()},
        ),
        (
            "stale_worker_heartbeats",
            workers,
            workers.worker_id,
            select(workers.worker_id).where(
                workers.last_seen_at < now - timedelta(days=settings.worker_metadata_retention_days)
            ),
            {},
        ),
    )
    return {
        name: await _process(session, model, key, query, limit, apply, **values)
        for name, model, key, query, values in eligible
    }


async def _main(apply: bool) -> None:
    settings = get_settings()
    database = Database(settings)
    try:
        async with database.require_session_factory()() as session, session.begin():
            report = await cleanup(session, settings, apply=apply)
        print(json.dumps({"mode": "apply" if apply else "dry-run", "rows_in_batch": report}))
    finally:
        await database.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="Commit one bounded cleanup batch")
    args = parser.parse_args()
    asyncio.run(_main(args.apply))


if __name__ == "__main__":
    main()
