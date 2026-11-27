"""Bounded recovery of expired leases and incomplete cancellation."""

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from crawlmind.config import Settings
from crawlmind.database.models import (
    AttemptStatus,
    DeadLetterTask,
    ExecutionAttempt,
    RunStatus,
    ScrapingRun,
    utc_now,
)
from crawlmind.execution.coordinator import add_execution_event


async def reconcile_expired_leases(
    sessions: async_sessionmaker[AsyncSession], settings: Settings
) -> int:
    now = utc_now()
    recovered = 0
    async with sessions() as session:
        runs = list(
            (
                await session.scalars(
                    select(ScrapingRun)
                    .join(ExecutionAttempt, ScrapingRun.active_attempt_id == ExecutionAttempt.id)
                    .where(
                        ExecutionAttempt.status == AttemptStatus.RUNNING.value,
                        ExecutionAttempt.lease_expires_at < now,
                    )
                    .order_by(ExecutionAttempt.lease_expires_at)
                    .limit(settings.outbox_batch_size)
                    .with_for_update(of=ScrapingRun, skip_locked=True)
                )
            ).all()
        )
        for run in runs:
            attempt = await session.get(ExecutionAttempt, run.active_attempt_id)
            if (
                attempt is None
                or attempt.lease_expires_at >= now
                or run.execution_generation != attempt.fencing_token
                or run.status != RunStatus.RUNNING.value
            ):
                continue
            attempt.status = AttemptStatus.LOST.value
            attempt.finished_at = now
            attempt.error_code = "lease_expired"
            attempt.error_message = "worker lease expired before completion"
            attempt.retryable = True
            run.active_attempt_id = None
            if run.cancellation_requested_at is not None:
                run.status = RunStatus.CANCELLED.value
                run.finished_at = now
            else:
                count = int(
                    await session.scalar(
                        select(func.count())
                        .select_from(ExecutionAttempt)
                        .where(ExecutionAttempt.run_id == run.id)
                    )
                    or 0
                )
                if count < run.maximum_attempts:
                    run.status = RunStatus.RETRYING.value
                    run.retry_count += 1
                    run.retry_reason = "lease_expired"
                    run.next_retry_at = now
                    add_execution_event(session, run, available_at=now)
                else:
                    run.status = RunStatus.FAILED.value
                    run.finished_at = now
                    run.error_code = "lease_expired"
                    run.error_message = "execution attempts exhausted after worker loss"
                    session.add(
                        DeadLetterTask(
                            run_id=run.id,
                            execution_attempt_id=attempt.id,
                            task_id=attempt.task_id,
                            failure_category="worker_lost",
                            error_code="lease_expired",
                            error_message=run.error_message,
                            attempt_count=count,
                            status="open",
                        )
                    )
            run.updated_at = now
            recovered += 1
        await session.commit()
    return recovered
