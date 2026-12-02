"""Transactional scraping-job CRUD and immutable version management."""

from collections.abc import Sequence
from typing import Any
from uuid import UUID

from sqlalchemy import Select, func, select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from crawlmind.auth.ownership import lock_active_owner
from crawlmind.config import Settings
from crawlmind.database.models import ScrapingJob, ScrapingJobVersion, utc_now
from crawlmind.jobs.errors import (
    JobConfigurationError,
    ResourceConflictError,
    ResourceNotFoundError,
)
from crawlmind.jobs.schemas import JobCreate, JobExecutionConfiguration, JobPatch
from crawlmind.records.normalization import content_fingerprint
from crawlmind.recovery.dom import candidate_safe
from crawlmind.recovery.repository import append_version, guard_job_verification
from crawlmind.recovery.schemas import CandidateField, PolicyMode, RecoveryPolicy
from crawlmind.scraping.models import ExtractionSchema, SelectorKind
from crawlmind.scraping.security import UrlSafetyPolicy


def version_payload(
    target_url: str,
    configuration: JobExecutionConfiguration,
    extraction_schema: ExtractionSchema,
) -> tuple[dict[str, Any], dict[str, Any], str]:
    config_data = configuration.model_dump(mode="json")
    if configuration.record_container is None:
        config_data.pop("record_container")
    if configuration.extraction_strategy == "deterministic":
        for key in ("extraction_strategy", "ai_fields", "ai_allow_fallback"):
            config_data.pop(key)
    config_data["target_url"] = target_url
    schema_data = extraction_schema.model_dump(mode="json")
    for field in schema_data["fields"]:
        if field["description"] is None:
            field.pop("description")
    digest = content_fingerprint({"configuration": config_data, "extraction_schema": schema_data})
    return config_data, schema_data, digest


def validate_recovery_policy(
    settings: Settings, policy: RecoveryPolicy, strategy: str, field_count: int
) -> None:
    if policy.mode == PolicyMode.DISABLED:
        return
    if strategy != "deterministic" or field_count > 20:
        raise JobConfigurationError(
            "recovery requires a deterministic schema with at most 20 fields"
        )
    if settings.broker_url is None:
        raise JobConfigurationError("recovery requires the task broker")


class JobService:
    def __init__(self, session: AsyncSession, settings: Settings, policy: UrlSafetyPolicy) -> None:
        self._session = session
        self._settings = settings
        self._policy = policy

    async def _validate_configuration(self, payload: JobCreate) -> None:
        config = payload.configuration
        if payload.recovery_policy is not None:
            validate_recovery_policy(
                self._settings,
                payload.recovery_policy,
                config.extraction_strategy,
                len(payload.extraction_schema.fields),
            )
        if config.record_container is not None and (
            config.extraction_strategy != "deterministic"
            or not config.identity_fields
            or not candidate_safe(
                CandidateField(
                    field="record", selector=config.record_container, kind=SelectorKind.CSS
                )
            )
        ):
            raise JobConfigurationError(
                "record containers require deterministic extraction, "
                "stable identity fields and safe CSS"
            )
        if config.extraction_strategy != "deterministic" and not self._settings.ai_enabled:
            raise JobConfigurationError("local AI is disabled")
        if config.pagination.max_pages > self._settings.max_job_pages:
            raise JobConfigurationError("job max_pages exceeds the global limit")
        if config.pagination.crawl_depth > self._settings.max_job_crawl_depth:
            raise JobConfigurationError("job crawl_depth exceeds the global limit")
        if config.concurrency_limit > self._settings.max_job_concurrency:
            raise JobConfigurationError("job concurrency exceeds the global limit")
        if config.request_timeout_seconds > self._settings.default_timeout_seconds:
            raise JobConfigurationError("job timeout exceeds the global limit")
        if config.requests_per_second > self._settings.default_requests_per_second:
            raise JobConfigurationError("job request rate exceeds the global limit")
        global_hosts = self._settings.allowed_hosts
        if global_hosts and any(
            not any(host == allowed or host.endswith(f".{allowed}") for allowed in global_hosts)
            for host in config.destination_allowlist
        ):
            raise JobConfigurationError("job destination allowlist would widen the global policy")
        destination = await self._policy.validate(str(payload.target_url))
        if config.destination_allowlist and not any(
            destination.host == allowed or destination.host.endswith(f".{allowed}")
            for allowed in config.destination_allowlist
        ):
            raise JobConfigurationError("target URL is outside the job destination allowlist")

    async def create(self, payload: JobCreate, *, owner_id: UUID | None = None) -> ScrapingJob:
        await self._validate_configuration(payload)
        target_url = str(payload.target_url)
        config, schema, digest = version_payload(
            target_url, payload.configuration, payload.extraction_schema
        )
        if owner_id is not None:
            await lock_active_owner(self._session, owner_id)
            count = await self._session.scalar(
                select(func.count())
                .select_from(ScrapingJob)
                .where(ScrapingJob.owner_id == owner_id, ScrapingJob.archived_at.is_(None))
            )
            if int(count or 0) >= self._settings.max_jobs_per_user:
                raise ResourceConflictError("job limit reached for this account")
        job = ScrapingJob(
            owner_id=owner_id,
            recovery_policy=payload.recovery_policy.model_dump(mode="json")
            if payload.recovery_policy
            else None,
            name=payload.name.strip(),
            description=payload.description,
            target_url=target_url,
            enabled=payload.enabled,
            current_version=1,
        )
        self._session.add(job)
        try:
            await self._session.flush()
            self._session.add(
                ScrapingJobVersion(
                    job_id=job.id,
                    version_number=1,
                    configuration=config,
                    extraction_schema=schema,
                    configuration_hash=digest,
                )
            )
            await self._session.commit()
        except IntegrityError as exc:
            await self._session.rollback()
            raise ResourceConflictError("job could not be created due to a conflict") from exc
        except SQLAlchemyError:
            await self._session.rollback()
            raise
        await self._session.refresh(job)
        return job

    async def get(self, job_id: UUID, *, include_archived: bool = True) -> ScrapingJob:
        statement = select(ScrapingJob).where(ScrapingJob.id == job_id)
        if not include_archived:
            statement = statement.where(ScrapingJob.archived_at.is_(None))
        job = await self._session.scalar(statement)
        if job is None:
            raise ResourceNotFoundError("scraping job was not found")
        return job

    async def list(
        self,
        *,
        page: int,
        page_size: int,
        enabled: bool | None,
        archived: bool | None,
        sort: str,
        order: str,
        owner_id: UUID | None = None,
        search: str | None = None,
    ) -> tuple[list[ScrapingJob], int]:
        statement: Select[tuple[ScrapingJob]] = select(ScrapingJob)
        count_statement = select(func.count()).select_from(ScrapingJob)
        conditions = []
        if owner_id is not None:
            conditions.append(ScrapingJob.owner_id == owner_id)
        if search:
            conditions.append(
                ScrapingJob.name.icontains(search, autoescape=True)
                | ScrapingJob.target_url.icontains(search, autoescape=True)
            )
        if enabled is not None:
            conditions.append(ScrapingJob.enabled == enabled)
        if archived is not None:
            conditions.append(
                ScrapingJob.archived_at.is_not(None)
                if archived
                else ScrapingJob.archived_at.is_(None)
            )
        if conditions:
            statement = statement.where(*conditions)
            count_statement = count_statement.where(*conditions)
        columns = {
            "created_at": ScrapingJob.created_at,
            "updated_at": ScrapingJob.updated_at,
            "name": ScrapingJob.name,
        }
        column = columns[sort]
        statement = statement.order_by(
            column.asc() if order == "asc" else column.desc(), ScrapingJob.id
        )
        statement = statement.offset((page - 1) * page_size).limit(page_size)
        return list((await self._session.scalars(statement)).all()), int(
            await self._session.scalar(count_statement) or 0
        )

    async def current_version(self, job: ScrapingJob) -> ScrapingJobVersion:
        version = await self._session.scalar(
            select(ScrapingJobVersion).where(
                ScrapingJobVersion.job_id == job.id,
                ScrapingJobVersion.version_number == job.current_version,
            )
        )
        if version is None:
            raise ResourceConflictError("job current version is missing")
        return version

    async def update(self, job_id: UUID, patch: JobPatch) -> ScrapingJob:
        job = await self.get(job_id, include_archived=False)
        current = await self.current_version(job)
        original_version, original_updated_at = job.current_version, job.updated_at
        original_hash = current.configuration_hash
        current_config_data = dict(current.configuration)
        current_target = str(current_config_data.pop("target_url"))
        configuration = JobExecutionConfiguration.model_validate(current_config_data)
        extraction = ExtractionSchema.model_validate(current.extraction_schema)
        target_url = str(patch.target_url) if patch.target_url is not None else current_target
        configuration = patch.configuration or configuration
        extraction = patch.extraction_schema or extraction
        validation = JobCreate(
            name=patch.name or job.name,
            description=patch.description
            if "description" in patch.model_fields_set
            else job.description,
            target_url=target_url,
            enabled=patch.enabled if patch.enabled is not None else job.enabled,
            configuration=configuration,
            extraction_schema=extraction,
            recovery_policy=patch.recovery_policy
            or (
                RecoveryPolicy.model_validate(job.recovery_policy) if job.recovery_policy else None
            ),
        )
        await self._session.rollback()
        await self._validate_configuration(validation)
        config, schema, digest = version_payload(target_url, configuration, extraction)
        locked_job = await self._session.get(ScrapingJob, job_id, with_for_update=True)
        if (
            locked_job is None
            or locked_job.archived_at is not None
            or locked_job.current_version != original_version
            or locked_job.updated_at != original_updated_at
        ):
            raise ResourceConflictError("job changed before update")
        job = locked_job
        execution_changed = digest != original_hash
        if patch.recovery_policy is not None:
            job.recovery_policy = patch.recovery_policy.model_dump(mode="json")
        if patch.name is not None:
            job.name = patch.name.strip()
        if "description" in patch.model_fields_set:
            job.description = patch.description
        if patch.enabled is not None:
            job.enabled = patch.enabled
        if execution_changed:
            next_version = job.current_version + 1
            self._session.add(
                ScrapingJobVersion(
                    job_id=job.id,
                    version_number=next_version,
                    configuration=config,
                    extraction_schema=schema,
                    configuration_hash=digest,
                )
            )
            job.current_version = next_version
            job.target_url = target_url
        job.updated_at = utc_now()
        try:
            await self._session.commit()
        except IntegrityError as exc:
            await self._session.rollback()
            raise ResourceConflictError("job update conflicted with another update") from exc
        await self._session.refresh(job)
        return job

    async def archive(self, job_id: UUID) -> None:
        job = await self.get(job_id)
        if job.archived_at is None:
            job.archived_at = utc_now()
            job.enabled = False
            job.updated_at = utc_now()
            await self._session.commit()

    async def versions(self, job_id: UUID) -> Sequence[ScrapingJobVersion]:
        await self.get(job_id)
        return list(
            (
                await self._session.scalars(
                    select(ScrapingJobVersion)
                    .where(ScrapingJobVersion.job_id == job_id)
                    .order_by(ScrapingJobVersion.version_number.desc())
                )
            ).all()
        )

    async def version(self, job_id: UUID, version_number: int) -> ScrapingJobVersion:
        version = await self._session.scalar(
            select(ScrapingJobVersion).where(
                ScrapingJobVersion.job_id == job_id,
                ScrapingJobVersion.version_number == version_number,
            )
        )
        if version is None:
            raise ResourceNotFoundError("scraping job version was not found")
        return version

    async def restore_version(
        self, job_id: UUID, number: int, expected_current: int | None
    ) -> ScrapingJobVersion:
        job = await self.get(job_id, include_archived=False)
        source = await self.version(job_id, number)
        original_current = expected_current if expected_current is not None else job.current_version
        snapshot, schema = dict(source.configuration), dict(source.extraction_schema)
        source_id = source.id
        payload = JobCreate(
            name=job.name,
            target_url=str(snapshot["target_url"]),
            configuration=JobExecutionConfiguration.model_validate(
                {k: v for k, v in snapshot.items() if k != "target_url"}
            ),
            extraction_schema=ExtractionSchema.model_validate(schema),
        )
        await self._session.rollback()
        await self._validate_configuration(payload)
        locked = await self._session.get(ScrapingJob, job_id, with_for_update=True)
        if (
            locked is None
            or locked.archived_at is not None
            or locked.current_version != original_current
        ):
            raise ResourceConflictError("job configuration changed before restore")
        await guard_job_verification(self._session, job_id)
        current = await self.current_version(locked)
        if current.configuration == snapshot and current.extraction_schema == schema:
            return current
        restored = append_version(
            self._session,
            locked,
            snapshot,
            schema,
            {
                "kind": "manual_restore",
                "source_version_id": str(source_id),
                "replaced_version_id": str(current.id),
            },
        )
        await self._session.commit()
        await self._session.refresh(restored)
        return restored
