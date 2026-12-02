"""Retriable recovery tasks, guarded promotion and verification finalization."""

import asyncio
import logging
from dataclasses import dataclass
from datetime import timedelta
from time import monotonic
from uuid import UUID

import httpx
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from crawlmind.ai.ollama import OllamaProvider
from crawlmind.ai.operations import inference_slot, run_cancellable
from crawlmind.ai.provider import AIError
from crawlmind.auth.ownership import admit_run, owner_enabled
from crawlmind.config import Settings
from crawlmind.database.models import (
    RECOVERY_ACTIVE,
    RecoveryAttempt,
    RecoveryCandidate,
    ScrapingJob,
    ScrapingJobVersion,
    ScrapingRun,
    SelectorProfile,
    WorkerHeartbeat,
    utc_now,
)
from crawlmind.execution.coordinator import TERMINAL_STATUSES, add_execution_event
from crawlmind.jobs.errors import ResourceConflictError, ResourceNotFoundError
from crawlmind.jobs.execution import (
    ScraperContextFactory,
    build_crawl_request,
    production_scraper_context_factory,
)
from crawlmind.recovery.ai import propose_ai
from crawlmind.recovery.dom import Document, InspectionError
from crawlmind.recovery.engine import Ranking, ValidatedPlan, rank_candidates, validate_plan
from crawlmind.recovery.inspection import load_config, network_category
from crawlmind.recovery.repository import (
    append_version,
    emit,
    enqueue,
    page_key,
    profiles_for,
    start_attempt,
)
from crawlmind.recovery.schemas import (
    Diagnostic,
    PageProfile,
    PolicyMode,
    RecoveryPolicy,
    SelectorPlan,
)
from crawlmind.scraping.crawler import Crawler
from crawlmind.scraping.models import ExtractionSchema, ScrapeResult

logger = logging.getLogger(__name__)
QUEUE_STATES = {"queued", "ai_queued", "approval_queued"}
ACTIVE_RUN = ("pending", "queued", "running", "retrying")
_TRANSITIONS = {
    "queued": {"analyzing", "failed", "cancelled"},
    "ai_queued": {"analyzing", "awaiting_approval", "failed", "cancelled"},
    "approval_queued": {"analyzing", "failed", "cancelled"},
    "analyzing": {
        "queued",
        "ai_queued",
        "approval_queued",
        "awaiting_approval",
        "verifying",
        "failed",
        "cancelled",
    },
    "awaiting_approval": {"approval_queued", "rejected", "cancelled", "failed"},
    "verifying": {"recovered", "rolled_back", "failed", "cancelled"},
    "failed": {"queued"},
}


def transition(
    session: AsyncSession, row: RecoveryAttempt, target: str, *, code: str | None = None
) -> None:
    if target not in _TRANSITIONS.get(row.status, set()):
        raise ResourceConflictError("invalid recovery state transition")
    previous = row.status
    row.status = target
    row.updated_at = utc_now()
    row.error_code = code
    if target != "analyzing":
        row.lease_expires_at = None
    row.completed_at = row.updated_at if target not in RECOVERY_ACTIVE else None
    emit(session, row, target, previous=previous, code=code, generation=row.generation)


@dataclass(frozen=True)
class Work:
    attempt: RecoveryAttempt
    version: ScrapingJobVersion
    profiles: list[PageProfile]
    historical_pages: frozenset[str]
    selected: RecoveryCandidate | None


class RecoveryService:
    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        settings: Settings,
        scraper_context_factory: ScraperContextFactory | None = None,
    ) -> None:
        self.sessions = sessions
        self.settings = settings
        self.scrapers = scraper_context_factory or production_scraper_context_factory(settings)

    @staticmethod
    async def lock(session: AsyncSession, attempt_id: UUID) -> RecoveryAttempt:
        row = await session.get(RecoveryAttempt, attempt_id, with_for_update=True)
        if row is None:
            raise ResourceNotFoundError("recovery attempt was not found")
        return row

    @staticmethod
    def _owns(row: RecoveryAttempt, token: int) -> bool:
        return (
            row.status == "analyzing"
            and row.generation == token
            and row.lease_expires_at is not None
            and row.lease_expires_at > utc_now()
        )

    @staticmethod
    async def _current_job(
        session: AsyncSession, row: RecoveryAttempt, source: ScrapingJobVersion
    ) -> ScrapingJob:
        job = await session.get(ScrapingJob, row.job_id, with_for_update=True)
        if (
            job is None
            or job.archived_at is not None
            or not job.enabled
            or not await owner_enabled(session, job.owner_id)
            or job.current_version != source.version_number
            or RecoveryPolicy.model_validate(job.recovery_policy or {})
            != RecoveryPolicy.model_validate(row.recovery_policy)
        ):
            raise ResourceConflictError("the recovery proposal is stale or its policy changed")
        return job

    async def submit(self, run_id: UUID) -> RecoveryAttempt:
        if self.settings.broker_url is None:
            raise ResourceConflictError("a task broker is required for recovery")
        async with self.sessions() as session:
            run = await session.get(ScrapingRun, run_id, with_for_update=True)
            if run is None:
                raise ResourceNotFoundError("scraping run was not found")
            existing = await session.scalar(
                select(RecoveryAttempt).where(RecoveryAttempt.original_run_id == run_id)
            )
            if existing is not None:
                return existing
            if run.status not in {"failed", "partially_succeeded"}:
                raise ResourceConflictError("only terminal extraction failures can be recovered")
            job = await session.get(ScrapingJob, run.job_id)
            version = await session.get(ScrapingJobVersion, run.job_version_id)
            if job is None or version is None or version.version_number != job.current_version:
                raise ResourceConflictError("the run configuration is stale")
            diagnostic = Diagnostic.model_validate(
                run.recovery_diagnostic or {"category": "unclassified"}
            )
            row = await start_attempt(
                session, run, RecoveryPolicy.model_validate(job.recovery_policy or {}), diagnostic
            )
            if row is None:
                raise ResourceConflictError(
                    "run is ineligible, recovery is disabled, or its cooldown is active"
                )
            await session.commit()
            return row

    async def approve(self, attempt_id: UUID, candidate_id: UUID) -> RecoveryAttempt:
        async with self.sessions() as session:
            row = await self.lock(session, attempt_id)
            if (
                row.selected_candidate_id == candidate_id
                and row.approval_kind == "manual"
                and row.status
                in {
                    "approval_queued",
                    "analyzing",
                    "verifying",
                    "recovered",
                    "rolled_back",
                }
            ):
                return row
            source = await session.get(ScrapingJobVersion, row.source_job_version_id)
            candidate = await session.get(RecoveryCandidate, candidate_id)
            if source is None or candidate is None or candidate.recovery_attempt_id != row.id:
                raise ResourceNotFoundError("recovery candidate was not found")
            if row.status != "awaiting_approval" or candidate.generation != row.generation:
                raise ResourceConflictError(
                    "the candidate is stale or recovery is not awaiting approval"
                )
            await self._current_job(session, row, source)
            row.selected_candidate_id = candidate.id
            row.approval_kind = "manual"
            row.stage = "promotion"
            row.generation += 1
            transition(session, row, "approval_queued")
            enqueue(session, row)
            await session.commit()
            return row

    async def act(self, attempt_id: UUID, action: str) -> RecoveryAttempt:
        async with self.sessions() as session:
            row = await self.lock(session, attempt_id)
            if action == "cancel":
                if row.status == "verifying" and row.verification_run_id is not None:
                    run = await session.get(
                        ScrapingRun, row.verification_run_id, with_for_update=True
                    )
                    if (
                        run is not None
                        and run.status in ACTIVE_RUN
                        and run.cancellation_requested_at is None
                    ):
                        run.cancellation_requested_at = utc_now()
                        if run.status != "running":
                            run.status, run.finished_at = "cancelled", utc_now()
                        emit(session, row, "verification_cancellation_requested")
                elif row.status in RECOVERY_ACTIVE:
                    transition(session, row, "cancelled")
            elif action == "reject" and row.status != "rejected":
                transition(session, row, "rejected")
            elif action == "retry":
                if row.status == "queued" and row.retry_count:
                    return row
                policy = RecoveryPolicy.model_validate(row.recovery_policy)
                if (
                    row.verification_run_id is not None
                    or row.retry_count + 1 >= policy.maximum_attempts
                ):
                    raise ResourceConflictError("recovery retry budget is exhausted")
                source = await session.get(ScrapingJobVersion, row.source_job_version_id)
                if source is None:
                    raise ResourceConflictError("recovery source version is unavailable")
                await self._current_job(session, row, source)
                if (
                    row.status == "failed"
                    and await session.scalar(
                        select(RecoveryAttempt.id).where(
                            RecoveryAttempt.job_id == row.job_id,
                            RecoveryAttempt.id != row.id,
                            RecoveryAttempt.status.in_(RECOVERY_ACTIVE),
                        )
                    )
                    is not None
                ):
                    raise ResourceConflictError("another recovery attempt is active")
                row.stage, row.selected_candidate_id, row.approval_kind = "analysis", None, None
                row.generation += 1
                row.retry_count += 1
                transition(session, row, "queued")
                enqueue(session, row)
            await session.commit()
            return row

    async def claim(self, attempt_id: UUID, generation: int) -> Work | None:
        async with self.sessions() as session:
            row = await self.lock(session, attempt_id)
            if row.status not in QUEUE_STATES or row.generation != generation:
                return None
            version = await session.get(ScrapingJobVersion, row.source_job_version_id)
            if version is None:
                transition(session, row, "failed", code="source_missing")
                await session.commit()
                return None
            try:
                await self._current_job(session, row, version)
            except ResourceConflictError:
                transition(session, row, "failed", code="stale_configuration")
                await session.commit()
                return None
            previous = await profiles_for(session, version.id, self.settings)
            selected = (
                await session.get(RecoveryCandidate, row.selected_candidate_id)
                if row.selected_candidate_id
                else None
            )
            transition(session, row, "analyzing")
            row.started_at = row.started_at or utc_now()
            row.execution_count += 1
            row.lease_expires_at = utc_now() + timedelta(
                seconds=self.settings.lease_duration_seconds
            )
            await session.commit()
            return Work(row, version, list(previous.values()), frozenset(previous), selected)

    async def _stopped(self, attempt_id: UUID, token: int) -> bool:
        async with self.sessions() as session:
            row = await self.lock(session, attempt_id)
            if not self._owns(row, token):
                return True
            row.lease_expires_at = utc_now() + timedelta(
                seconds=self.settings.lease_duration_seconds
            )
            await session.commit()
            return False

    async def _fetch(self, version: ScrapingJobVersion) -> list[ScrapeResult]:
        config = load_config(version)
        request = build_crawl_request(
            self.settings, config, str(version.configuration["target_url"]), None
        )
        request.max_pages = min(request.max_pages, self.settings.recovery_max_pages)
        async with self.scrapers(config) as scraper:
            result = await Crawler(scraper).crawl(request)
        if result.errors:
            raise InspectionError(network_category(result.errors))
        if not result.pages:
            raise InspectionError("missing_validation_pages")
        return result.pages

    async def execute(self, attempt_id: UUID, token: int) -> None:
        work = await self.claim(attempt_id, token)
        if work is None:
            return
        try:
            budget = min(
                self.settings.recovery_timeout_seconds,
                self.settings.task_soft_time_limit_seconds - 1,
            )
            deadline = asyncio.get_running_loop().time() + budget
            async with asyncio.timeout_at(deadline):
                await run_cancellable(
                    self._evaluate(work, deadline),
                    lambda: self._stopped(attempt_id, token),
                    self.settings.cancellation_polling_interval_seconds,
                )
        except asyncio.CancelledError:
            task = asyncio.current_task()
            if task is not None and task.cancelling():
                raise
        except (TimeoutError, InspectionError, ValueError) as exc:
            code = (
                exc.code
                if isinstance(exc, InspectionError)
                else "recovery_timeout"
                if isinstance(exc, TimeoutError)
                else "invalid_recovery_input"
            )
            await self.fail(attempt_id, token, code)
        except Exception as exc:
            logger.warning("recovery task failed", extra={"exception_type": type(exc).__name__})
            await self.fail(attempt_id, token, "recovery_task_failed")

    async def fail(self, attempt_id: UUID, token: int, code: str) -> None:
        async with self.sessions() as session:
            row = await self.lock(session, attempt_id)
            if self._owns(row, token):
                transition(session, row, "failed", code=code)
                await session.commit()

    async def _evaluate(self, work: Work, deadline: float) -> None:
        started = monotonic()
        config = load_config(work.version)
        schema = ExtractionSchema.model_validate(work.version.extraction_schema)
        raw = await self._fetch(work.version)
        documents = [Document(page.html, page.final_url, page.status_code) for page in raw]
        policy = RecoveryPolicy.model_validate(work.attempt.recovery_policy)
        if work.attempt.stage == "promotion":
            if work.selected is None:
                raise InspectionError("candidate_missing")
            plan = SelectorPlan.model_validate(work.selected.plan)
            validated = validate_plan(plan, schema, config, documents, work.profiles)
            if validated.score < policy.minimum_score or validated.independent_samples < int(
                work.selected.evidence_summary.get("independent_samples", 1)
            ):
                raise InspectionError("candidate_revalidation_failed")
            async with self.sessions() as session:
                row = await self.lock(session, work.attempt.id)
                if self._owns(row, work.attempt.generation):
                    await self._promote(session, row, work.version, work.selected, validated)
                    await session.commit()
            return
        diagnostic = Diagnostic.model_validate(work.attempt.diagnostic)
        ranking = rank_candidates(
            schema, config, documents, work.profiles, diagnostic, policy.maximum_changed_fields
        )
        ai_code = None
        ai_ms = None
        ai_calls = 0
        assisted = set()
        if work.attempt.stage == "ai":
            if not self.settings.ai_enabled:
                ai_code = "ai_disabled"
            else:
                stamp = monotonic()
                async with httpx.AsyncClient(
                    trust_env=False,
                    timeout=httpx.Timeout(self.settings.ai_timeout_seconds, connect=3),
                ) as client:
                    provider = OllamaProvider(
                        self.settings.model_copy(update={"ai_max_retries": 0}), client
                    )
                    try:
                        # Reserve time to persist deterministic results if the model stalls.
                        ai_deadline = min(
                            deadline - 2,
                            asyncio.get_running_loop().time() + self.settings.ai_timeout_seconds,
                        )
                        async with (
                            asyncio.timeout_at(ai_deadline),
                            inference_slot(self.sessions, self.settings),
                        ):
                            suggestions = await propose_ai(
                                provider,
                                self.settings,
                                raw[0].html,
                                schema,
                                diagnostic,
                                work.profiles,
                                [
                                    dict(field=change.field, selector=change.selector)
                                    for candidate in ranking.candidates[:2]
                                    for change in candidate.plan.fields
                                ],
                                config.record_container,
                            )
                        if suggestions:
                            revised = rank_candidates(
                                schema,
                                config,
                                documents,
                                work.profiles,
                                diagnostic,
                                policy.maximum_changed_fields,
                                suggestions,
                            )
                            assisted = {
                                tuple((f.field, f.selector) for f in c.plan.fields)
                                for c in revised.candidates
                            } - {
                                tuple((f.field, f.selector) for f in c.plan.fields)
                                for c in ranking.candidates
                            }
                            merged = {p.signature: p for p in revised.candidates}
                            deterministic = {p.signature: p for p in ranking.candidates}
                            merged.update(deterministic)
                            combined = sorted(
                                merged.values(),
                                key=lambda x: (-x.score, x.signature not in deterministic),
                            )[:12]
                            ranking = Ranking(
                                combined,
                                revised.rejected,
                                len(combined) > 1 and combined[0].score - combined[1].score < 0.10,
                            )
                    except AIError as exc:
                        ai_code = exc.code
                    except TimeoutError:
                        ai_code = "ai_timeout"
                    ai_calls = provider.usage.calls
                ai_ms = round((monotonic() - stamp) * 1000)
        await self._save_analysis(
            work,
            ranking,
            assisted,
            ai_code,
            ai_ms,
            ai_calls,
            round((monotonic() - started) * 1000),
            len(work.historical_pages & {page_key(document.url) for document in documents}),
        )

    async def _save_analysis(
        self,
        work: Work,
        ranking: Ranking,
        assisted: set[tuple[tuple[str, str], ...]],
        ai_code: str | None,
        ai_ms: int | None,
        ai_calls: int,
        elapsed_ms: int,
        historical_agreement: int,
    ) -> None:
        async with self.sessions() as session:
            row = await self.lock(session, work.attempt.id)
            if not self._owns(row, work.attempt.generation):
                return
            try:
                await self._current_job(session, row, work.version)
            except ResourceConflictError:
                transition(session, row, "failed", code="stale_configuration")
                await session.commit()
                return
            policy = RecoveryPolicy.model_validate(row.recovery_policy)
            best = ranking.candidates[0] if ranking.candidates else None
            row.summary = {
                "ambiguous": ranking.ambiguous,
                "valid_candidates": len(ranking.candidates),
                "rejected_candidates": ranking.rejected,
                "ai_error": ai_code,
                "ai_ms": ai_ms,
                "ai_calls": ai_calls,
                "analysis_ms": elapsed_ms,
                "historical_page_agreement": historical_agreement,
            }
            row.ai_assistance_used |= bool(ai_calls)
            row.confidence_score = best.score if best else None
            candidates = []
            for validated in ranking.candidates:
                candidate = RecoveryCandidate(
                    recovery_attempt_id=row.id,
                    generation=row.generation,
                    generation_method="ai"
                    if tuple((f.field, f.selector) for f in validated.plan.fields) in assisted
                    else "deterministic",
                    plan=validated.plan.model_dump(mode="json"),
                    validation_score=validated.score,
                    score_breakdown=validated.components,
                    evidence_summary={
                        "independent_samples": validated.independent_samples,
                        "records": validated.records,
                        "match_counts": validated.counts,
                    },
                )
                session.add(candidate)
                candidates.append(candidate)
            await session.flush()
            if (
                policy.allow_ai
                and row.stage == "analysis"
                and (best is None or ranking.ambiguous or best.score < policy.minimum_score)
            ):
                cutoff = utc_now() - timedelta(seconds=self.settings.worker_offline_after_seconds)
                online = await session.scalar(
                    select(WorkerHeartbeat.worker_id)
                    .where(
                        WorkerHeartbeat.last_seen_at >= cutoff,
                        WorkerHeartbeat.status == "online",
                        WorkerHeartbeat.queues.contains(["ai"]),
                    )
                    .limit(1)
                )
                if self.settings.ai_enabled and online is not None:
                    row.stage, row.generation = "ai", row.generation + 1
                    transition(session, row, "ai_queued")
                    enqueue(session, row)
                    await session.commit()
                    return
                row.summary = {
                    **row.summary,
                    "ai_error": "ai_worker_unavailable"
                    if self.settings.ai_enabled
                    else "ai_disabled",
                }
            config = load_config(work.version)
            if (
                best is not None
                and policy.mode == PolicyMode.AUTO_RECOVER
                and not ranking.ambiguous
                and row.stage == "analysis"
                and best.score >= max(0.95, policy.minimum_score)
                and best.independent_samples >= 2
                and historical_agreement == best.independent_samples
                and best.records >= policy.minimum_samples
                and len(work.profiles) >= 2
                and best.plan.container == config.record_container
                and len(best.plan.fields) == 1
                and best.plan.fields[0].field not in config.identity_fields
            ):
                row.approval_kind = "automatic"
                try:
                    await self._promote(session, row, work.version, candidates[0], best)
                except ResourceConflictError:
                    row.approval_kind = None
                    transition(session, row, "awaiting_approval", code="promotion_conflict")
            elif best is not None and best.score >= policy.minimum_score:
                transition(session, row, "awaiting_approval")
            else:
                transition(session, row, "failed", code=ai_code or "no_valid_candidate")
            await session.commit()

    async def _promote(
        self,
        session: AsyncSession,
        row: RecoveryAttempt,
        source: ScrapingJobVersion,
        candidate: RecoveryCandidate,
        validated: ValidatedPlan,
    ) -> None:
        if not self._owns(row, row.generation):
            raise ResourceConflictError("recovery generation has expired")
        job = await self._current_job(session, row, source)
        if (
            await session.scalar(
                select(ScrapingRun.id).where(
                    ScrapingRun.job_id == job.id, ScrapingRun.status.in_(ACTIVE_RUN)
                )
            )
            is not None
        ):
            raise ResourceConflictError("the job has an active run")
        if not await admit_run(session, job, self.settings):
            raise ResourceConflictError("account cannot admit a verification run")
        if not self._owns(row, row.generation):
            raise ResourceConflictError("recovery generation has expired")
        config = dict(source.configuration)
        if validated.plan.container is not None:
            config["record_container"] = validated.plan.container
        version = append_version(
            session,
            job,
            config,
            validated.schema.model_dump(mode="json"),
            {
                "kind": "promotion",
                "attempt_id": str(row.id),
                "source_version_id": str(source.id),
                "candidate_id": str(candidate.id),
                "approval": row.approval_kind,
            },
        )
        await session.flush()
        verification = ScrapingRun(
            job_id=job.id,
            job_version_id=version.id,
            status="pending",
            trigger_type="async",
            correlation_id=f"recovery:{row.id}",
            maximum_attempts=1,
        )
        session.add(verification)
        await session.flush()
        if not self._owns(row, row.generation):
            raise InspectionError("stale_recovery_lease")
        add_execution_event(session, verification)
        row.selected_candidate_id = candidate.id
        row.promoted_job_version_id, row.verification_run_id = version.id, verification.id
        row.confidence_score = validated.score
        transition(session, row, "verifying")

    async def finish_verification(self, verification_run_id: UUID) -> None:
        async with self.sessions() as session:
            row = await session.scalar(
                select(RecoveryAttempt)
                .where(
                    RecoveryAttempt.verification_run_id == verification_run_id,
                    RecoveryAttempt.status == "verifying",
                )
                .with_for_update()
            )
            if row is None:
                return
            run = await session.get(ScrapingRun, verification_run_id)
            if run is None or run.status not in TERMINAL_STATUSES:
                return
            job = await session.get(ScrapingJob, row.job_id, with_for_update=True)
            promoted = (
                await session.get(ScrapingJobVersion, row.promoted_job_version_id)
                if row.promoted_job_version_id
                else None
            )
            if (
                not job
                or not promoted
                or job.current_version != promoted.version_number
                or job.archived_at is not None
            ):
                transition(session, row, "failed", code="verification_version_superseded")
            elif (
                run.status == "succeeded"
                and (run.recovery_diagnostic or {}).get("category") == "verification_passed"
            ):
                transition(session, row, "recovered")
            else:
                policy = RecoveryPolicy.model_validate(row.recovery_policy)
                source = await session.get(ScrapingJobVersion, row.source_job_version_id)
                if policy.auto_rollback and source is not None:
                    rollback = append_version(
                        session,
                        job,
                        source.configuration,
                        source.extraction_schema,
                        {
                            "kind": "rollback",
                            "attempt_id": str(row.id),
                            "source_version_id": str(source.id),
                            "promoted_version_id": str(promoted.id),
                        },
                    )
                    await session.flush()
                    row.rollback_job_version_id = rollback.id
                    transition(session, row, "rolled_back", code="verification_failed")
                else:
                    transition(session, row, "failed", code="verification_failed")
            await session.commit()

    async def reconcile(self) -> None:
        now = utc_now()
        async with self.sessions() as session:
            superseded = (
                await session.scalars(
                    select(RecoveryAttempt)
                    .join(ScrapingJob, ScrapingJob.id == RecoveryAttempt.job_id)
                    .join(
                        ScrapingJobVersion,
                        ScrapingJobVersion.id == RecoveryAttempt.source_job_version_id,
                    )
                    .where(
                        RecoveryAttempt.status.in_((*QUEUE_STATES, "awaiting_approval")),
                        (
                            (ScrapingJob.current_version != ScrapingJobVersion.version_number)
                            | ScrapingJob.archived_at.is_not(None)
                            | ScrapingJob.enabled.is_(False)
                        ),
                    )
                    .limit(self.settings.outbox_batch_size)
                    .with_for_update(of=RecoveryAttempt, skip_locked=True)
                )
            ).all()
            for row in superseded:
                transition(session, row, "failed", code="stale_configuration")
            await session.flush()
            expired = (
                await session.scalars(
                    select(RecoveryAttempt)
                    .where(
                        (
                            (RecoveryAttempt.status == "analyzing")
                            & (RecoveryAttempt.lease_expires_at <= now)
                        )
                        | (
                            (RecoveryAttempt.status.in_(QUEUE_STATES))
                            & (
                                RecoveryAttempt.updated_at
                                < now
                                - timedelta(seconds=self.settings.broker_visibility_timeout_seconds)
                            )
                        ),
                    )
                    .order_by(RecoveryAttempt.updated_at)
                    .limit(self.settings.outbox_batch_size)
                    .with_for_update(skip_locked=True)
                )
            ).all()
            for row in expired:
                policy = RecoveryPolicy.model_validate(row.recovery_policy)
                if row.status == "ai_queued":
                    if (
                        row.confidence_score is not None
                        and row.confidence_score >= policy.minimum_score
                    ):
                        latest = await session.scalar(
                            select(func.max(RecoveryCandidate.generation)).where(
                                RecoveryCandidate.recovery_attempt_id == row.id,
                                RecoveryCandidate.generation_method == "deterministic",
                            )
                        )
                        prior = (
                            await session.scalars(
                                select(RecoveryCandidate)
                                .where(
                                    RecoveryCandidate.recovery_attempt_id == row.id,
                                    RecoveryCandidate.generation == latest,
                                )
                                .limit(12)
                            )
                        ).all()
                        for candidate in prior:
                            session.add(
                                RecoveryCandidate(
                                    recovery_attempt_id=row.id,
                                    generation=row.generation,
                                    generation_method=candidate.generation_method,
                                    plan=candidate.plan,
                                    validation_score=candidate.validation_score,
                                    score_breakdown=candidate.score_breakdown,
                                    evidence_summary=candidate.evidence_summary,
                                )
                            )
                        transition(
                            session,
                            row,
                            "awaiting_approval" if prior else "failed",
                            code="ai_queue_timeout",
                        )
                    else:
                        transition(session, row, "failed", code="ai_queue_timeout")
                elif row.status in QUEUE_STATES or row.retry_count + 1 >= policy.maximum_attempts:
                    transition(session, row, "failed", code="delivery_or_lease_expired")
                else:
                    row.generation += 1
                    row.retry_count += 1
                    transition(
                        session,
                        row,
                        {"analysis": "queued", "ai": "ai_queued", "promotion": "approval_queued"}[
                            row.stage
                        ],
                    )
                    enqueue(session, row)
            stalled = (
                await session.scalars(
                    select(ScrapingRun)
                    .join(
                        RecoveryAttempt,
                        RecoveryAttempt.verification_run_id == ScrapingRun.id,
                    )
                    .where(
                        RecoveryAttempt.status == "verifying",
                        ScrapingRun.status.in_(("pending", "queued")),
                        ScrapingRun.created_at
                        < now - timedelta(seconds=self.settings.broker_visibility_timeout_seconds),
                    )
                    .limit(self.settings.outbox_batch_size)
                    .with_for_update(of=ScrapingRun, skip_locked=True)
                )
            ).all()
            for run in stalled:
                run.status, run.finished_at, run.error_code = (
                    "failed",
                    now,
                    "verification_delivery_expired",
                )
                run.updated_at = now
            await session.flush()
            verification_ids = (
                await session.scalars(
                    select(ScrapingRun.id)
                    .join(
                        RecoveryAttempt,
                        RecoveryAttempt.verification_run_id == ScrapingRun.id,
                    )
                    .where(
                        RecoveryAttempt.status == "verifying",
                        ScrapingRun.status.in_(TERMINAL_STATUSES),
                    )
                    .limit(self.settings.outbox_batch_size)
                )
            ).all()
            cutoff = now - timedelta(days=self.settings.recovery_profile_retention_days)
            stale = (
                select(SelectorProfile.id)
                .where(SelectorProfile.updated_at < cutoff)
                .order_by(SelectorProfile.updated_at)
                .limit(self.settings.outbox_batch_size)
                .with_for_update(skip_locked=True)
            )
            await session.execute(delete(SelectorProfile).where(SelectorProfile.id.in_(stale)))
            await session.commit()
        for run_id in verification_ids:
            await self.finish_verification(run_id)
