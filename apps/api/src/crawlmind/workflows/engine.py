"""Execute fenced workflow steps and reconcile their durable dependencies."""

import asyncio
from datetime import timedelta
from uuid import UUID

from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from crawlmind.ai.provider import AIError
from crawlmind.auth.ownership import owner_enabled
from crawlmind.config import Settings
from crawlmind.database.models import ScrapingJob, ScrapingJobVersion, ScrapingRun, utc_now
from crawlmind.database.workflows import (
    NotificationDelivery,
    Workflow,
    WorkflowArtifact,
    WorkflowNodeRun,
    WorkflowRun,
    WorkflowVersion,
)
from crawlmind.execution.coordinator import TERMINAL_STATUSES, cancel_scraping_run, queue_version
from crawlmind.jobs.errors import JobError, ResourceConflictError

from .changes import detect, observations
from .graph import PreparedGraph, prepare
from .message import public_source_url, render_template
from .notifications import make_delivery
from .processing import WorkflowFailure, export, input_rows, process
from .repository import ACTIVE_WORKFLOWS, TERMINAL_NODES, advance, event
from .schemas import ChangeConfig, Graph, NodeConfig, NotifyConfig, ScrapeConfig, WorkflowData


async def cancel(session: AsyncSession, run: WorkflowRun, reason: str = "cancelled") -> None:
    if run.status not in ACTIVE_WORKFLOWS:
        return
    now = utc_now()
    failed = reason in {"workflow_deadline", "workflow_configuration_unavailable"}
    if not failed:
        run.cancellation_requested_at = now
    nodes = await session.scalars(
        select(WorkflowNodeRun).where(
            WorkflowNodeRun.workflow_run_id == run.id,
            WorkflowNodeRun.status.not_in(TERMINAL_NODES),
        )
    )
    for node in nodes:
        if node.linked_scraping_run_id:
            child = await session.scalar(
                select(ScrapingRun)
                .join(
                    ScrapingJob,
                    ScrapingRun.job_id == ScrapingJob.id,
                )
                .where(
                    ScrapingRun.id == node.linked_scraping_run_id,
                    ScrapingJob.owner_id == run.owner_id,
                )
                .with_for_update(of=ScrapingRun)
            )
            if child is not None:
                cancel_scraping_run(child)
        await session.execute(
            update(NotificationDelivery)
            .where(
                NotificationDelivery.node_run_id == node.id,
                NotificationDelivery.status.in_(("pending", "retrying")),
            )
            .values(status="cancelled")
        )
        node.status = "failed" if failed else "cancelled"
        node.error_code, node.finished_at = reason, now
        node.lease_expires_at = None
        node.generation += 1
        event(session, run.id, "node_finished", node, status=node.status, reason=reason)
    run.status = "failed" if failed else "cancelled"
    run.finished_at = now
    event(session, run.id, "run_finished", reason=reason, status=run.status)


class WorkflowEngine:
    def __init__(self, sessions: async_sessionmaker[AsyncSession], settings: Settings) -> None:
        self.sessions, self.settings = sessions, settings

    async def _plan(self, session: AsyncSession, run: WorkflowRun) -> PreparedGraph:
        version = await session.get(WorkflowVersion, run.workflow_version_id)
        if version is None or version.workflow_id != run.workflow_id:
            raise WorkflowFailure("workflow_version_unavailable")
        return prepare(Graph.model_validate(version.graph), self.settings)

    async def _locked(
        self,
        session: AsyncSession,
        node_id: UUID,
        generation: int,
        status: str,
    ) -> tuple[WorkflowRun, WorkflowNodeRun] | None:
        run_id = await session.scalar(
            select(WorkflowNodeRun.workflow_run_id).where(
                WorkflowNodeRun.id == node_id,
            )
        )
        run = await session.get(WorkflowRun, run_id, with_for_update=True) if run_id else None
        if (
            run is None
            or run.status not in ACTIVE_WORKFLOWS
            or run.deadline_at <= utc_now()
            or not await owner_enabled(session, run.owner_id)
        ):
            return None
        node = await session.get(WorkflowNodeRun, node_id)
        if node is None or node.generation != generation or node.status != status:
            return None
        if status == "running" and (
            node.lease_expires_at is None or node.lease_expires_at <= utc_now()
        ):
            return None
        return run, node

    def _renew(self, run: WorkflowRun, node: WorkflowNodeRun) -> None:
        node.lease_expires_at = min(
            run.deadline_at,
            utc_now() + timedelta(seconds=self.settings.lease_duration_seconds),
        )

    async def _claim(self, node_id: UUID, generation: int) -> float | None:
        async with self.sessions() as session, session.begin():
            target = await self._locked(session, node_id, generation, "queued")
            if target is None:
                return None
            run, node = target
            try:
                plan = await self._plan(session, run)
            except (JobError, WorkflowFailure):
                await cancel(session, run, "workflow_configuration_unavailable")
                return None
            now = utc_now()
            run.status, run.started_at = "running", run.started_at or now
            node.status, node.started_at = "running", node.started_at or now
            node.error_code = None
            node.attempt_count += 1
            self._renew(run, node)
            event(session, run.id, "node_started", node, attempt=node.attempt_count)
            return min(
                plan.nodes[node.node_id].timeout_seconds
                or self.settings.workflow_node_timeout_seconds,
                (run.deadline_at - now).total_seconds(),
            )

    async def _heartbeat(self, node_id: UUID, generation: int) -> None:
        while True:
            await asyncio.sleep(self.settings.heartbeat_interval_seconds)
            async with self.sessions() as session, session.begin():
                target = await self._locked(session, node_id, generation, "running")
                if target is None:
                    return
                self._renew(*target)

    async def execute(self, node_id: UUID, generation: int) -> None:
        timeout = await self._claim(node_id, generation)
        if timeout is None:
            return
        heartbeat = asyncio.create_task(self._heartbeat(node_id, generation))
        try:
            async with asyncio.timeout(timeout):
                await self._perform(node_id, generation)
        except TimeoutError:
            await self._fail(node_id, generation, WorkflowFailure("node_timeout", retryable=True))
        except WorkflowFailure as exc:
            await self._fail(node_id, generation, exc)
        except AIError as exc:
            await self._fail(
                node_id,
                generation,
                WorkflowFailure(
                    "ai_disabled" if exc.code == "ai_disabled" else "ai_admission_unavailable",
                    retryable=exc.code in {"ai_queue_full", "ai_queue_busy"},
                ),
            )
        except JobError:
            await self._fail(node_id, generation, WorkflowFailure("node_resource_unavailable"))
        finally:
            heartbeat.cancel()
            await asyncio.gather(heartbeat, return_exceptions=True)

    async def _input(
        self, session: AsyncSession, run: WorkflowRun, node: WorkflowNodeRun
    ) -> WorkflowData:
        refs = (node.input_reference or {}).get("node_run_ids", [])
        inputs: list[WorkflowData] = []
        for reference in refs:
            parent = await session.get(WorkflowNodeRun, UUID(reference))
            if parent is None or parent.workflow_run_id != run.id or parent.status != "succeeded":
                raise WorkflowFailure("input_reference_unavailable")
            data = WorkflowData.model_validate(parent.output)
            if data.observation_reference and data.source_run_id:
                source = await observations(
                    session, self.settings, run.owner_id, data.source_run_id
                )
                data.rows = [entry.data for entry in source]
                data.grounded = [entry.grounded for entry in source]
                data.observation_reference = False
            inputs.append(data)
            if (
                sum(len(item.rows) for item in inputs) > self.settings.workflow_max_records
                or sum(len(item.model_dump_json().encode()) for item in inputs)
                > self.settings.workflow_max_output_bytes
            ):
                raise WorkflowFailure("workflow_input_limit")
        return input_rows(inputs, self.settings.workflow_max_records)

    async def _scrape(
        self,
        session: AsyncSession,
        run: WorkflowRun,
        node: WorkflowNodeRun,
        config: NodeConfig,
    ) -> None:
        scrape = ScrapeConfig.model_validate(config.config)
        job = await session.scalar(
            select(ScrapingJob)
            .where(
                ScrapingJob.id == scrape.job_id,
                ScrapingJob.owner_id == run.owner_id,
            )
            .with_for_update()
        )
        version = (
            await session.get(ScrapingJobVersion, node.resolved_job_version_id)
            if node.resolved_job_version_id
            else None
        )
        if (
            job is None
            or not job.enabled
            or job.archived_at
            or version is None
            or version.job_id != job.id
        ):
            raise WorkflowFailure("pinned_scraping_job_unavailable")
        try:
            async with session.begin_nested():
                child = await queue_version(
                    session,
                    self.settings,
                    job,
                    version,
                    correlation_id=f"workflow:{run.id}",
                    idempotency_key=f"workflow-node:{node.id}",
                )
        except (IntegrityError, ResourceConflictError) as exc:
            raise WorkflowFailure("scrape_admission_blocked", retryable=True) from exc
        node.linked_scraping_run_id = child.id
        self._waiting(session, node)

    @staticmethod
    def _waiting(session: AsyncSession, node: WorkflowNodeRun) -> None:
        node.status, node.lease_expires_at = "waiting", None
        event(session, node.workflow_run_id, "node_waiting", node)

    async def _output(
        self,
        session: AsyncSession,
        run: WorkflowRun,
        node: WorkflowNodeRun,
        config: NodeConfig,
        data: WorkflowData,
    ) -> WorkflowData | None:
        if config.type == "change_detection":
            return await detect(
                session, self.settings, run, node, data, ChangeConfig.model_validate(config.config)
            )
        if config.type in {"csv", "json"}:
            artifact = WorkflowArtifact(
                node_run_id=node.id,
                format=config.type,
                content=export(config, data.rows, self.settings.workflow_max_output_bytes),
                expires_at=utc_now() + timedelta(days=self.settings.workflow_output_retention_days),
            )
            session.add(artifact)
            await session.flush()
            return WorkflowData(kind="artifact", artifact_id=artifact.id, amount=data.amount)
        if config.type == "notification":
            notification = NotifyConfig.model_validate(config.config)
            workflow = await session.get(Workflow, run.workflow_id)
            job = await session.get(ScrapingJob, data.job_id) if data.job_id else None
            if data.kind == "changes" and not data.rows:
                return WorkflowData(kind="receipt")
            row = data.rows[0] if data.rows else {}
            if data.kind == "changes":
                source_url = row.get("source_url")
            else:
                source = (
                    await session.get(ScrapingRun, data.source_run_id)
                    if data.source_run_id
                    else None
                )
                version = (
                    await session.get(ScrapingJobVersion, source.job_version_id)
                    if source and job and job.id == source.job_id
                    else None
                )
                source_url = version.configuration.get("target_url") if version else None
            message = render_template(
                notification.template,
                {
                    "workflow.name": workflow.name if workflow else "",
                    "workflow.run_id": str(run.id),
                    "job.name": job.name if job and job.owner_id == run.owner_id else "",
                    "record.title": row.get("title"),
                    "record.source_url": public_source_url(source_url),
                    "change.field": row.get("field"),
                    "change.previous_value": row.get("previous_value"),
                    "change.current_value": row.get("current_value"),
                    "change.percentage": row.get("percentage_change"),
                    "change.detected_at": row.get("detected_at"),
                },
            )
            delivery = await make_delivery(
                session,
                self.settings,
                run.owner_id,
                notification.channel_id,
                message,
                node_id=node.id,
                job_id=job.id if job and job.owner_id == run.owner_id else None,
            )
            if delivery.status != "delivered":
                self._waiting(session, node)
                return None
            return WorkflowData(kind="receipt", amount=1)
        return process(config, data)

    async def _perform(self, node_id: UUID, generation: int) -> None:
        async with self.sessions() as session, session.begin():
            target = await self._locked(session, node_id, generation, "running")
            if target is None:
                return
            run, node = target
            lease = node.lease_expires_at
            plan = await self._plan(session, run)
            config = plan.nodes[node.node_id]
            if node.node_type == "scrape_job":
                await self._scrape(session, run, node, config)
            else:
                data = await self._input(session, run, node)
                output = await self._output(session, run, node, config, data)
                if output is not None:
                    if (
                        len(output.model_dump_json().encode())
                        > self.settings.workflow_max_output_bytes
                    ):
                        raise WorkflowFailure("workflow_output_limit")
                    self._finish(session, node, output)
            if lease is None or lease <= utc_now():
                raise WorkflowFailure("node_lease_expired", retryable=True)
            await advance(session, self.settings, run, plan)

    @staticmethod
    def _finish(
        session: AsyncSession,
        node: WorkflowNodeRun,
        output: WorkflowData | None,
        reason: str | None = None,
    ) -> None:
        node.status = "succeeded" if output is not None else "failed"
        node.output = output.model_dump(mode="json") if output is not None else None
        node.error_code, node.finished_at, node.lease_expires_at = reason, utc_now(), None
        event(
            session, node.workflow_run_id, "node_finished", node, status=node.status, reason=reason
        )

    def _retry(
        self,
        session: AsyncSession,
        node: WorkflowNodeRun,
        config: NodeConfig,
        failure: WorkflowFailure,
    ) -> None:
        if not failure.retryable or node.attempt_count >= min(
            config.attempts, self.settings.workflow_max_attempts
        ):
            self._finish(session, node, None, failure.code)
            return
        node.status, node.lease_expires_at, node.error_code = "retrying", None, failure.code
        node.available_at = utc_now() + timedelta(seconds=min(60, 2**node.attempt_count))
        event(
            session,
            node.workflow_run_id,
            "node_retrying",
            node,
            reason=failure.code,
            attempt=node.attempt_count,
        )

    async def _fail(self, node_id: UUID, generation: int, failure: WorkflowFailure) -> None:
        async with self.sessions() as session, session.begin():
            target = await self._locked(session, node_id, generation, "running")
            if target is None:
                return
            run, node = target
            plan = await self._plan(session, run)
            self._retry(session, node, plan.nodes[node.node_id], failure)
            await advance(session, self.settings, run, plan)

    async def _check_waiting(
        self, session: AsyncSession, node: WorkflowNodeRun, config: NodeConfig
    ) -> None:
        if node.linked_scraping_run_id:
            child = await session.get(ScrapingRun, node.linked_scraping_run_id)
            if child is None:
                self._finish(session, node, None, "child_run_unavailable")
            elif child.status in TERMINAL_STATUSES:
                settings = ScrapeConfig.model_validate(config.config)
                if child.status == "succeeded" or (
                    child.status == "partially_succeeded" and settings.allow_partial
                ):
                    self._finish(
                        session,
                        node,
                        WorkflowData(
                            kind="records",
                            source_run_id=child.id,
                            job_id=child.job_id,
                            amount=child.records_extracted,
                            observation_reference=True,
                        ),
                    )
                else:
                    self._finish(session, node, None, "child_run_" + child.status)
        elif node.node_type == "notification":
            delivery = await session.scalar(
                select(NotificationDelivery).where(NotificationDelivery.node_run_id == node.id)
            )
            if delivery is None:
                self._finish(session, node, None, "delivery_unavailable")
            elif delivery.status == "delivered":
                self._finish(session, node, WorkflowData(kind="receipt", amount=1))
            elif delivery.status in {"failed", "cancelled", "outcome_unknown"}:
                self._finish(
                    session, node, None, delivery.error_code or "delivery_" + delivery.status
                )

    async def reconcile(self) -> None:
        async with self.sessions() as session:
            active = (
                await session.scalars(
                    select(WorkflowRun.id)
                    .where(
                        WorkflowRun.status.in_(ACTIVE_WORKFLOWS),
                    )
                    .order_by(WorkflowRun.created_at)
                )
            ).all()
        for run_id in active:
            async with self.sessions() as session, session.begin():
                run = await session.get(WorkflowRun, run_id, with_for_update={"skip_locked": True})
                if run is None or run.status not in ACTIVE_WORKFLOWS:
                    continue
                if not await owner_enabled(session, run.owner_id):
                    await cancel(session, run, "owner_disabled")
                    continue
                now = utc_now()
                if run.deadline_at <= now:
                    await cancel(session, run, "workflow_deadline")
                    continue
                try:
                    plan = await self._plan(session, run)
                except (JobError, WorkflowFailure):
                    await cancel(session, run, "workflow_configuration_unavailable")
                    continue
                nodes = await session.scalars(
                    select(WorkflowNodeRun).where(
                        WorkflowNodeRun.workflow_run_id == run.id,
                        WorkflowNodeRun.status.in_(("waiting", "running", "queued")),
                    )
                )
                for node in nodes:
                    config = plan.nodes[node.node_id]
                    if node.status == "waiting":
                        await self._check_waiting(session, node, config)
                        if (
                            node.status == "waiting"
                            and node.started_at
                            and node.started_at
                            + timedelta(
                                seconds=config.timeout_seconds
                                or self.settings.workflow_node_timeout_seconds,
                            )
                            <= now
                        ):
                            if node.linked_scraping_run_id:
                                child = await session.get(
                                    ScrapingRun, node.linked_scraping_run_id, with_for_update=True
                                )
                                if child is not None:
                                    cancel_scraping_run(child)
                            await session.execute(
                                update(NotificationDelivery)
                                .where(
                                    NotificationDelivery.node_run_id == node.id,
                                    NotificationDelivery.status.in_(("pending", "retrying")),
                                )
                                .values(status="cancelled")
                            )
                            self._finish(session, node, None, "node_dependency_timeout")
                    elif (
                        node.status == "running"
                        and node.lease_expires_at
                        and node.lease_expires_at <= now
                    ):
                        self._retry(
                            session,
                            node,
                            config,
                            WorkflowFailure("node_lease_expired", retryable=True),
                        )
                    elif (
                        node.status == "queued"
                        and node.queued_at
                        and node.queued_at
                        <= now
                        - timedelta(
                            seconds=self.settings.broker_visibility_timeout_seconds,
                        )
                    ):
                        self._retry(
                            session,
                            node,
                            config,
                            WorkflowFailure(
                                "node_publication_timeout",
                                retryable=node.generation - node.attempt_count
                                < self.settings.workflow_max_attempts,
                            ),
                        )
                await advance(session, self.settings, run, plan)

    async def purge(self) -> None:
        now = utc_now()
        async with self.sessions() as session, session.begin():
            await session.execute(
                delete(WorkflowArtifact).where(
                    WorkflowArtifact.id.in_(
                        select(WorkflowArtifact.id)
                        .where(
                            WorkflowArtifact.expires_at <= now,
                        )
                        .limit(self.settings.outbox_batch_size)
                    )
                )
            )
            cutoff = now - timedelta(days=self.settings.workflow_output_retention_days)
            eligible = (
                select(WorkflowNodeRun.id)
                .join(WorkflowRun)
                .where(
                    WorkflowRun.finished_at <= cutoff,
                    WorkflowNodeRun.output.is_not(None),
                )
                .limit(self.settings.outbox_batch_size)
            )
            await session.execute(
                update(WorkflowNodeRun).where(WorkflowNodeRun.id.in_(eligible)).values(output=None)
            )
