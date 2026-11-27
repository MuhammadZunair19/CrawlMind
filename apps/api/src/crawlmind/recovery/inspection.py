"""Run integration. Keep raw documents transient and persist only structural summaries."""

import re
from dataclasses import dataclass, field
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from crawlmind.config import Settings
from crawlmind.database.models import (
    RecoveryAttempt,
    RecoveryCandidate,
    ScrapingJob,
    ScrapingJobVersion,
    ScrapingRun,
)
from crawlmind.jobs.schemas import JobExecutionConfiguration
from crawlmind.records.normalization import record_identity
from crawlmind.recovery.dom import Document, InspectionError, inspect_page
from crawlmind.recovery.engine import eligible_changes, validate_plan
from crawlmind.recovery.repository import (
    MAX_PROFILES,
    page_key,
    profiles_for,
    start_attempt,
    write_profiles,
)
from crawlmind.recovery.schemas import (
    Diagnostic,
    PageProfile,
    PolicyMode,
    RecoveryPolicy,
    SelectorPlan,
)
from crawlmind.scraping.models import CrawlResult, ExtractionSchema, ScrapeResult


class ExtractionInspectionFailure(ValueError):
    """The normal run failed deterministic validation and carries a safe diagnostic."""


def load_config(version: ScrapingJobVersion) -> JobExecutionConfiguration:
    return JobExecutionConfiguration.model_validate(
        {k: v for k, v in version.configuration.items() if k != "target_url"}
    )


def network_category(errors: dict[str, str]) -> str:
    text = " ".join(value[:180] for value in list(errors.values())[:8])
    categories = (
        (r"UnsafeUrlError", "destination_rejected"),
        (r"RobotsDeniedError", "robots_denied"),
        (r"\b(401|403|407|429)\b", "access_restriction"),
        (r"\b404\b", "http_not_found"),
        (r"\b5[0-9]{2}\b", "http_server_error"),
        (r"Timeout", "network_timeout"),
        (r"ConnectError|DNS", "network_connect_error"),
    )
    return next(
        (category for pattern, category in categories if re.search(pattern, text)), "fetch_failure"
    )


@dataclass
class Inspection:
    policy: RecoveryPolicy
    history: dict[str, PageProfile]
    verification_plan: SelectorPlan | None = None
    source_schema: ExtractionSchema | None = None
    source_config: JobExecutionConfiguration | None = None
    minimum_verification_pages: int = 1
    new_profiles: dict[str, PageProfile] = field(default_factory=dict)
    diagnostic: Diagnostic | None = None

    @property
    def verifying(self) -> bool:
        return self.verification_plan is not None

    def apply(
        self, crawl: CrawlResult, schema: ExtractionSchema, config: JobExecutionConfiguration
    ) -> CrawlResult:
        pages: list[ScrapeResult] = []
        errors = dict(crawl.errors)
        diagnostics: list[Diagnostic] = []
        documents: list[Document] = []
        for page in crawl.pages:
            try:
                document = Document(page.html, page.final_url, page.status_code)
                if self.verifying:
                    documents.append(document)
                key = page_key(page.final_url)
                known = self.history.get(key)
                result = inspect_page(
                    document,
                    schema,
                    config.field_formats,
                    config.record_container,
                    None if self.verifying else known,
                )
                if result.issues:
                    diagnostic = eligible_changes(
                        document, result, schema, config, list(self.history.values())
                    )
                    diagnostics.append(diagnostic)
                    errors[page.final_url] = diagnostic.category
                    continue
                keys = [
                    record_identity(row, config.identity_fields, page.final_url)
                    for row in result.records
                ]
                if len(keys) != len(set(keys)):
                    raise InspectionError("duplicate_record_identity")
                if result.profile is not None and len(self.new_profiles) < MAX_PROFILES:
                    self.new_profiles[key] = result.profile
                pages.extend(
                    page.model_copy(update={"data": data, "evidence": evidence})
                    for data, evidence in zip(result.records, result.evidence, strict=True)
                )
            except (InspectionError, ValueError) as exc:
                category = exc.code if isinstance(exc, InspectionError) else "invalid_record"
                errors[page.final_url] = category
                diagnostics.append(Diagnostic(category=category))
        if self.verifying:
            try:
                assert self.source_schema and self.source_config and self.verification_plan
                if errors or len({doc.url for doc in documents}) < self.minimum_verification_pages:
                    raise InspectionError("verification_incomplete")
                validate_plan(
                    self.verification_plan,
                    self.source_schema,
                    self.source_config,
                    documents,
                    list(self.history.values()),
                )
            except (InspectionError, ValueError):
                self.diagnostic = Diagnostic(category="verification_failed")
                self.new_profiles.clear()
                return CrawlResult(pages=[], errors={"verification": "verification_failed"})
            self.diagnostic = Diagnostic(category="verification_passed")
        elif errors:
            eligible = [d for d in diagnostics if d.eligible]
            restricted = next((d for d in diagnostics if d.category == "access_restriction"), None)
            if crawl.errors and network_category(crawl.errors) in {
                "access_restriction",
                "robots_denied",
                "destination_rejected",
            }:
                restricted = Diagnostic(category=network_category(crawl.errors))
            if restricted is not None:
                self.diagnostic = restricted
            elif eligible:
                primary = eligible[0]
                fields = sorted({name for d in eligible for name in d.fields})
                self.diagnostic = primary.model_copy(
                    update={
                        "fields": fields,
                        "original_selectors": {
                            f.name: f.selector for f in schema.fields if f.name in fields
                        },
                        "container_missing": any(d.container_missing for d in eligible),
                        "field_issues": {
                            name: issue for d in eligible for name, issue in d.field_issues.items()
                        },
                    }
                )
            else:
                self.diagnostic = next(
                    iter(diagnostics), Diagnostic(category=network_category(errors))
                )
        else:
            self.diagnostic = Diagnostic(category="healthy")
        return CrawlResult(pages=pages, errors=errors)

    async def persist(
        self,
        session: AsyncSession,
        run: ScrapingRun,
        settings: Settings,
        *,
        save_profiles: bool,
    ) -> None:
        if self.diagnostic is not None:
            run.recovery_diagnostic = self.diagnostic.model_dump(mode="json")
        if save_profiles and (self.policy.mode != PolicyMode.DISABLED or self.verifying):
            await write_profiles(session, run.job_version_id, self.new_profiles)
        if (
            not self.verifying
            and self.diagnostic
            and settings.broker_url is not None
            and run.status in {"failed", "partially_succeeded"}
            and self.diagnostic.eligible
        ):
            await start_attempt(session, run, self.policy, self.diagnostic)


async def prepare_inspection(
    sessions: async_sessionmaker[AsyncSession],
    settings: Settings,
    version: ScrapingJobVersion,
    run_id: UUID,
    config: JobExecutionConfiguration,
) -> Inspection | None:
    if config.extraction_strategy != "deterministic":
        return None
    async with sessions() as session:
        job = await session.get(ScrapingJob, version.job_id)
        policy = (
            RecoveryPolicy.model_validate(job.recovery_policy or {}) if job else RecoveryPolicy()
        )
        verification = await session.scalar(
            select(RecoveryAttempt).where(RecoveryAttempt.verification_run_id == run_id)
        )
        if verification is not None:
            source = await session.get(ScrapingJobVersion, verification.source_job_version_id)
            candidate = (
                await session.get(RecoveryCandidate, verification.selected_candidate_id)
                if verification.selected_candidate_id
                else None
            )
            if source is None or candidate is None:
                raise ExtractionInspectionFailure("verification_provenance_missing")
            return Inspection(
                policy,
                await profiles_for(session, source.id, settings),
                SelectorPlan.model_validate(candidate.plan),
                ExtractionSchema.model_validate(source.extraction_schema),
                load_config(source),
                int(candidate.evidence_summary.get("independent_samples", 1)),
            )
        if policy.mode == PolicyMode.DISABLED and config.record_container is None:
            return None
        return Inspection(policy, await profiles_for(session, version.id, settings))
