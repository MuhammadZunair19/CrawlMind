"""Phase 2 relational model; PostgreSQL is the source of truth."""

import enum
from datetime import UTC, datetime
from typing import Any, ClassVar
from uuid import UUID, uuid4

from pgvector.sqlalchemy import Vector  # type: ignore[import-untyped]
from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def utc_now() -> datetime:
    return datetime.now(UTC)


class Base(DeclarativeBase):
    type_annotation_map: ClassVar[dict[Any, Any]] = {dict[str, Any]: JSONB}


class RunStatus(enum.StrEnum):
    PENDING = "pending"
    QUEUED = "queued"
    RUNNING = "running"
    RETRYING = "retrying"
    SUCCEEDED = "succeeded"
    PARTIALLY_SUCCEEDED = "partially_succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"


class TriggerType(enum.StrEnum):
    MANUAL = "manual"
    ASYNC = "async"
    SCHEDULED = "scheduled"
    REPLAY = "replay"


class AttemptStatus(enum.StrEnum):
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"
    LOST = "lost"


class OutboxStatus(enum.StrEnum):
    PENDING = "pending"
    PUBLISHING = "publishing"
    PUBLISHED = "published"
    FAILED = "failed"


class ScrapingJob(Base):
    __tablename__ = "scraping_jobs"

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid4)
    owner_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("users.id", name="fk_scraping_jobs_owner", ondelete="RESTRICT"), index=True
    )
    name: Mapped[str] = mapped_column(String(200), nullable=False, index=True)
    description: Mapped[str | None] = mapped_column(Text)
    target_url: Mapped[str] = mapped_column(Text, nullable=False)
    enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    current_version: Mapped[int] = mapped_column(Integer, nullable=False)
    recovery_policy: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, server_default=text("CURRENT_TIMESTAMP")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        onupdate=utc_now,
        server_default=text("CURRENT_TIMESTAMP"),
    )
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)

    versions: Mapped[list["ScrapingJobVersion"]] = relationship(
        back_populates="job", cascade="all, delete-orphan"
    )
    runs: Mapped[list["ScrapingRun"]] = relationship(back_populates="job")


class ScrapingJobVersion(Base):
    __tablename__ = "scraping_job_versions"
    __table_args__ = (
        UniqueConstraint("job_id", "version_number", name="uq_job_version_number"),
        CheckConstraint("version_number > 0", name="ck_job_version_positive"),
        Index("ix_job_versions_job_created", "job_id", "created_at"),
    )

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid4)
    job_id: Mapped[UUID] = mapped_column(
        ForeignKey("scraping_jobs.id", ondelete="CASCADE"), nullable=False
    )
    version_number: Mapped[int] = mapped_column(Integer, nullable=False)
    configuration: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    extraction_schema: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    configuration_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    recovery_provenance: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, server_default=text("CURRENT_TIMESTAMP")
    )

    job: Mapped[ScrapingJob] = relationship(back_populates="versions")


class ScrapingRun(Base):
    __tablename__ = "scraping_runs"
    __table_args__ = (
        CheckConstraint(
            "status IN ("
            "'pending','queued','running','retrying','succeeded','partially_succeeded',"
            "'failed','cancelled'"
            ")",
            name="ck_scraping_runs_status",
        ),
        CheckConstraint(
            "trigger_type IN ('manual','async','scheduled','replay')",
            name="ck_scraping_runs_trigger_type",
        ),
        CheckConstraint(
            "duration_ms IS NULL OR duration_ms >= 0", name="ck_runs_duration_nonnegative"
        ),
        CheckConstraint(
            "retry_count >= 0 AND maximum_attempts > 0 AND execution_generation >= 0",
            name="ck_runs_retry_bounds",
        ),
        CheckConstraint(
            "pages_processed >= 0 AND records_extracted >= 0 AND "
            "records_inserted >= 0 AND duplicates_skipped >= 0",
            name="ck_runs_counters_nonnegative",
        ),
        Index("ix_runs_job_created", "job_id", "created_at"),
        Index("ix_runs_status_created", "status", "created_at"),
        Index(
            "uq_runs_job_idempotency_key",
            "job_id",
            "idempotency_key",
            unique=True,
            postgresql_where=text("idempotency_key IS NOT NULL"),
        ),
        Index(
            "uq_active_run_per_job",
            "job_id",
            unique=True,
            postgresql_where=text("status IN ('pending','queued','running','retrying')"),
        ),
    )

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid4)
    job_id: Mapped[UUID] = mapped_column(
        ForeignKey("scraping_jobs.id", ondelete="RESTRICT"), nullable=False
    )
    job_version_id: Mapped[UUID] = mapped_column(
        ForeignKey("scraping_job_versions.id", ondelete="RESTRICT"), nullable=False
    )
    status: Mapped[str] = mapped_column(String(32), nullable=False, default=RunStatus.PENDING.value)
    trigger_type: Mapped[str] = mapped_column(
        String(20), nullable=False, default=TriggerType.MANUAL.value
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    duration_ms: Mapped[int | None] = mapped_column(BigInteger)
    http_pages: Mapped[int | None] = mapped_column(Integer)
    browser_pages: Mapped[int | None] = mapped_column(Integer)
    pages_processed: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    records_extracted: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    records_inserted: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    duplicates_skipped: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    error_code: Mapped[str | None] = mapped_column(String(100))
    error_message: Mapped[str | None] = mapped_column(Text)
    recovery_diagnostic: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    queued_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancellation_requested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    idempotency_key: Mapped[str | None] = mapped_column(String(200))
    submission_fingerprint: Mapped[str | None] = mapped_column(String(64))
    retry_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    maximum_attempts: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default=text("1")
    )
    active_attempt_id: Mapped[UUID | None] = mapped_column(
        ForeignKey(
            "execution_attempts.id",
            name="fk_runs_active_attempt",
            ondelete="SET NULL",
            use_alter=True,
        )
    )
    execution_generation: Mapped[int] = mapped_column(
        BigInteger, nullable=False, default=0, server_default=text("0")
    )
    retry_reason: Mapped[str | None] = mapped_column(Text)
    next_retry_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    correlation_id: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, server_default=text("CURRENT_TIMESTAMP")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        onupdate=utc_now,
        server_default=text("CURRENT_TIMESTAMP"),
    )

    job: Mapped[ScrapingJob] = relationship(back_populates="runs")
    version: Mapped[ScrapingJobVersion] = relationship()


class ExtractedRecord(Base):
    __tablename__ = "extracted_records"
    __table_args__ = (
        UniqueConstraint("job_id", "record_key", name="uq_records_job_record_key"),
        Index("ix_records_job_last_seen", "job_id", "last_seen_at"),
        Index("ix_records_content_hash", "content_hash"),
        Index("ix_records_source_url", "source_url"),
    )

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid4)
    job_id: Mapped[UUID] = mapped_column(
        ForeignKey("scraping_jobs.id", ondelete="RESTRICT"), nullable=False
    )
    first_seen_run_id: Mapped[UUID] = mapped_column(
        ForeignKey("scraping_runs.id", ondelete="RESTRICT"), nullable=False
    )
    last_seen_run_id: Mapped[UUID] = mapped_column(
        ForeignKey("scraping_runs.id", ondelete="RESTRICT"), nullable=False
    )
    source_url: Mapped[str] = mapped_column(Text, nullable=False)
    canonical_source_url: Mapped[str] = mapped_column(Text, nullable=False)
    record_key: Mapped[str] = mapped_column(String(64), nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    data: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    extraction_evidence: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    schema_version: Mapped[int] = mapped_column(Integer, nullable=False)
    first_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, server_default=text("CURRENT_TIMESTAMP")
    )
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, server_default=text("CURRENT_TIMESTAMP")
    )


class RunRecordObservation(Base):
    __tablename__ = "run_record_observations"
    __table_args__ = (
        UniqueConstraint("run_id", "record_id", name="uq_observation_run_record"),
        Index("ix_observations_record_observed", "record_id", "observed_at"),
    )

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid4)
    run_id: Mapped[UUID] = mapped_column(
        ForeignKey("scraping_runs.id", ondelete="CASCADE"), nullable=False
    )
    record_id: Mapped[UUID] = mapped_column(
        ForeignKey("extracted_records.id", ondelete="RESTRICT"), nullable=False
    )
    source_url: Mapped[str] = mapped_column(Text, nullable=False)
    observed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, server_default=text("CURRENT_TIMESTAMP")
    )
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    observed_data: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    extraction_evidence: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    schema_version: Mapped[int] = mapped_column(Integer, nullable=False)


class ExecutionAttempt(Base):
    __tablename__ = "execution_attempts"
    __table_args__ = (
        UniqueConstraint("run_id", "attempt_number", name="uq_attempt_run_number"),
        UniqueConstraint("task_id", name="uq_attempt_task_id"),
        CheckConstraint("attempt_number > 0", name="ck_attempt_number_positive"),
        CheckConstraint("fencing_token > 0", name="ck_attempt_fencing_positive"),
        CheckConstraint(
            "status IN ('running','succeeded','failed','cancelled','lost')",
            name="ck_execution_attempt_status",
        ),
        Index("ix_attempts_run_created", "run_id", "created_at"),
        Index("ix_attempts_lease", "status", "lease_expires_at"),
    )

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid4)
    run_id: Mapped[UUID] = mapped_column(
        ForeignKey("scraping_runs.id", ondelete="CASCADE"), nullable=False
    )
    attempt_number: Mapped[int] = mapped_column(Integer, nullable=False)
    task_id: Mapped[str] = mapped_column(String(200), nullable=False)
    worker_id: Mapped[str] = mapped_column(String(200), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    heartbeat_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    lease_expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    fencing_token: Mapped[int] = mapped_column(BigInteger, nullable=False)
    error_code: Mapped[str | None] = mapped_column(String(100))
    error_message: Mapped[str | None] = mapped_column(Text)
    retryable: Mapped[bool | None] = mapped_column(Boolean)
    duration_ms: Mapped[int | None] = mapped_column(BigInteger)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, server_default=text("CURRENT_TIMESTAMP")
    )


class AIOperation(Base):
    __tablename__ = "ai_operations"
    __table_args__ = (
        CheckConstraint(
            "status IN ('queued','running','succeeded','failed','cancelled')",
            name="ck_ai_operation_status",
        ),
        CheckConstraint(
            "operation_type IN ('schema','selectors','extract','embedding','job_extract')",
            name="ck_ai_operation_type",
        ),
        CheckConstraint("generation >= 0", name="ck_ai_operation_generation"),
        Index("ix_ai_operation_status_lease", "status", "lease_expires_at"),
        Index("ix_ai_operation_created", "created_at", "id"),
    )

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid4)
    owner_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("users.id", name="fk_ai_operations_owner", ondelete="RESTRICT"), index=True
    )
    run_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("scraping_runs.id", ondelete="CASCADE"), index=True
    )
    job_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("scraping_jobs.id", ondelete="CASCADE"), index=True
    )
    operation_type: Mapped[str] = mapped_column(String(24))
    status: Mapped[str] = mapped_column(String(16))
    provider: Mapped[str] = mapped_column(String(32))
    model_identifier: Mapped[str | None] = mapped_column(String(160))
    model_version: Mapped[str | None] = mapped_column(String(120))
    prompt_name: Mapped[str | None] = mapped_column(String(40))
    prompt_version: Mapped[str | None] = mapped_column(String(20))
    correlation_id: Mapped[str] = mapped_column(String(100))
    request_data: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    result: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    usage: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    validation: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    error_code: Mapped[str | None] = mapped_column(String(64))
    error_message: Mapped[str | None] = mapped_column(String(300))
    generation: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancellation_requested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, server_default=text("CURRENT_TIMESTAMP")
    )


class RecordEmbedding(Base):
    __tablename__ = "record_embeddings"
    __table_args__ = (
        UniqueConstraint(
            "record_id",
            "model_identifier",
            "model_version",
            "field_key",
            name="uq_embedding_record_model_fields",
        ),
        CheckConstraint(
            "embedding_dimensions BETWEEN 1 AND 2000 "
            "AND vector_dims(embedding) = embedding_dimensions",
            name="ck_embedding_dimensions",
        ),
    )

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid4)
    record_id: Mapped[UUID] = mapped_column(
        ForeignKey("extracted_records.id", ondelete="CASCADE"), index=True
    )
    content_hash: Mapped[str] = mapped_column(String(64))
    model_identifier: Mapped[str] = mapped_column(String(160))
    model_version: Mapped[str] = mapped_column(String(120))
    field_key: Mapped[str] = mapped_column(String(64))
    fields: Mapped[list[str]] = mapped_column(JSONB)
    embedding_dimensions: Mapped[int] = mapped_column(Integer)
    embedding: Mapped[Any] = mapped_column(Vector())
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, server_default=text("CURRENT_TIMESTAMP")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, server_default=text("CURRENT_TIMESTAMP")
    )


RECOVERY_ACTIVE = (
    "queued",
    "analyzing",
    "ai_queued",
    "awaiting_approval",
    "approval_queued",
    "verifying",
)
_RECOVERY_ACTIVE_SQL = ",".join(f"'{status}'" for status in RECOVERY_ACTIVE)


class SelectorProfile(Base):
    __tablename__ = "selector_profiles"
    __table_args__ = (
        UniqueConstraint("job_version_id", "page_key", name="uq_selector_profile_version_page"),
        Index("ix_selector_profiles_updated_at", "updated_at"),
        CheckConstraint("sample_count > 0", name="ck_selector_profile_sample_count"),
    )

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid4)
    job_version_id: Mapped[UUID] = mapped_column(
        ForeignKey("scraping_job_versions.id", ondelete="CASCADE")
    )
    page_key: Mapped[str] = mapped_column(String(64))
    structural_fingerprint: Mapped[str] = mapped_column(String(64))
    historical_profile: Mapped[dict[str, Any]] = mapped_column(JSONB)
    sample_count: Mapped[int] = mapped_column(Integer, default=1, server_default=text("1"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, server_default=text("CURRENT_TIMESTAMP")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, server_default=text("CURRENT_TIMESTAMP")
    )


class RecoveryAttempt(Base):
    __tablename__ = "recovery_attempts"
    __table_args__ = (
        UniqueConstraint("original_run_id", name="uq_recovery_original_run"),
        UniqueConstraint("verification_run_id", name="uq_recovery_verification_run"),
        Index(
            "uq_active_recovery_per_job",
            "job_id",
            unique=True,
            postgresql_where=text(f"status IN ({_RECOVERY_ACTIVE_SQL})"),
        ),
        Index("ix_recovery_status_updated", "status", "updated_at"),
        Index("ix_recovery_job_created", "job_id", "created_at"),
        CheckConstraint(
            f"status IN ({_RECOVERY_ACTIVE_SQL},"
            "'recovered','rejected','failed','rolled_back','cancelled')",
            name="ck_recovery_status",
        ),
        CheckConstraint(
            "generation >= 0 AND execution_count >= 0 AND retry_count >= 0",
            name="ck_recovery_attempt_count",
        ),
    )

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid4)
    job_id: Mapped[UUID] = mapped_column(ForeignKey("scraping_jobs.id", ondelete="RESTRICT"))
    original_run_id: Mapped[UUID] = mapped_column(
        ForeignKey("scraping_runs.id", ondelete="RESTRICT")
    )
    source_job_version_id: Mapped[UUID] = mapped_column(
        ForeignKey("scraping_job_versions.id", ondelete="RESTRICT")
    )
    promoted_job_version_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("scraping_job_versions.id", ondelete="RESTRICT")
    )
    rollback_job_version_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("scraping_job_versions.id", ondelete="RESTRICT")
    )
    verification_run_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("scraping_runs.id", ondelete="RESTRICT")
    )
    selected_candidate_id: Mapped[UUID | None] = mapped_column(
        ForeignKey(
            "recovery_candidates.id",
            name="fk_recovery_selected_candidate",
            use_alter=True,
            ondelete="SET NULL",
        )
    )
    status: Mapped[str] = mapped_column(String(24))
    stage: Mapped[str] = mapped_column(String(16))
    failure_category: Mapped[str] = mapped_column(String(48))
    diagnostic: Mapped[dict[str, Any]] = mapped_column(JSONB)
    recovery_policy: Mapped[dict[str, Any]] = mapped_column(JSONB)
    summary: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    approval_kind: Mapped[str | None] = mapped_column(String(16))
    error_code: Mapped[str | None] = mapped_column(String(64))
    confidence_score: Mapped[float | None]
    ai_assistance_used: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false")
    )
    generation: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    execution_count: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    retry_count: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, server_default=text("CURRENT_TIMESTAMP")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, server_default=text("CURRENT_TIMESTAMP")
    )


class RecoveryCandidate(Base):
    __tablename__ = "recovery_candidates"
    __table_args__ = (
        Index("ix_recovery_candidates_attempt_score", "recovery_attempt_id", "validation_score"),
        CheckConstraint("validation_score BETWEEN 0 AND 1", name="ck_recovery_candidate_score"),
    )

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid4)
    recovery_attempt_id: Mapped[UUID] = mapped_column(
        ForeignKey("recovery_attempts.id", ondelete="CASCADE")
    )
    generation: Mapped[int] = mapped_column(Integer)
    generation_method: Mapped[str] = mapped_column(String(16))
    plan: Mapped[dict[str, Any]] = mapped_column(JSONB)
    validation_score: Mapped[float]
    score_breakdown: Mapped[dict[str, Any]] = mapped_column(JSONB)
    evidence_summary: Mapped[dict[str, Any]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, server_default=text("CURRENT_TIMESTAMP")
    )


class RecoveryEvent(Base):
    __tablename__ = "recovery_events"
    __table_args__ = (
        Index("ix_recovery_event_attempt_created", "recovery_attempt_id", "created_at"),
    )

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid4)
    recovery_attempt_id: Mapped[UUID] = mapped_column(
        ForeignKey("recovery_attempts.id", ondelete="CASCADE")
    )
    event_type: Mapped[str] = mapped_column(String(40))
    event_metadata: Mapped[dict[str, Any]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, server_default=text("CURRENT_TIMESTAMP")
    )


class TaskOutbox(Base):
    __tablename__ = "task_outbox"
    __table_args__ = (
        UniqueConstraint("event_key", name="uq_outbox_event_key"),
        CheckConstraint(
            "status IN ('pending','publishing','published','failed')",
            name="ck_task_outbox_status",
        ),
        Index("ix_outbox_dispatch", "status", "available_at", "created_at"),
        CheckConstraint(
            "num_nonnulls(run_id, ai_operation_id, recovery_attempt_id, "
            "workflow_node_run_id, notification_delivery_id) = 1",
            name="ck_outbox_one_target",
        ),
    )

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid4)
    run_id: Mapped[UUID | None] = mapped_column(ForeignKey("scraping_runs.id", ondelete="CASCADE"))
    ai_operation_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("ai_operations.id", ondelete="CASCADE", name="fk_outbox_ai_operation"),
        index=True,
    )
    recovery_attempt_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("recovery_attempts.id", ondelete="CASCADE", name="fk_outbox_recovery_attempt"),
        index=True,
    )
    workflow_node_run_id: Mapped[UUID | None] = mapped_column(
        ForeignKey(
            "workflow_node_runs.id",
            ondelete="CASCADE",
            name="fk_outbox_workflow_node_run_id",
        ),
        index=True,
    )
    notification_delivery_id: Mapped[UUID | None] = mapped_column(
        ForeignKey(
            "notification_deliveries.id",
            ondelete="CASCADE",
            name="fk_outbox_notification_delivery_id",
        ),
        index=True,
    )
    event_key: Mapped[str] = mapped_column(String(250), nullable=False)
    event_type: Mapped[str] = mapped_column(String(100), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    available_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    publish_attempts: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    last_error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, server_default=text("CURRENT_TIMESTAMP")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, server_default=text("CURRENT_TIMESTAMP")
    )


class Schedule(Base):
    __tablename__ = "schedules"
    __table_args__ = (
        CheckConstraint("overlap_policy IN ('skip')", name="ck_schedule_overlap_policy"),
        CheckConstraint("misfire_policy IN ('skip','coalesce')", name="ck_schedule_misfire_policy"),
        CheckConstraint("misfire_grace_seconds >= 0", name="ck_schedule_misfire_grace"),
        Index("ix_schedules_due", "enabled", "next_run_at"),
        Index("ix_schedules_job_archived", "job_id", "archived_at"),
    )

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid4)
    job_id: Mapped[UUID] = mapped_column(
        ForeignKey("scraping_jobs.id", ondelete="RESTRICT"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    cron_expression: Mapped[str] = mapped_column(String(100), nullable=False)
    timezone: Mapped[str] = mapped_column(String(100), nullable=False)
    enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    overlap_policy: Mapped[str] = mapped_column(String(20), nullable=False)
    misfire_policy: Mapped[str] = mapped_column(String(20), nullable=False)
    misfire_grace_seconds: Mapped[int] = mapped_column(
        Integer, nullable=False, default=300, server_default=text("300")
    )
    next_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_run_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("scraping_runs.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, server_default=text("CURRENT_TIMESTAMP")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, server_default=text("CURRENT_TIMESTAMP")
    )
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ScheduleOccurrence(Base):
    __tablename__ = "schedule_occurrences"
    __table_args__ = (
        UniqueConstraint("schedule_id", "scheduled_for", name="uq_schedule_occurrence"),
        CheckConstraint(
            "status IN ('created','skipped','coalesced','failed')",
            name="ck_schedule_occurrence_status",
        ),
        Index("ix_occurrences_schedule_created", "schedule_id", "created_at"),
    )

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid4)
    schedule_id: Mapped[UUID] = mapped_column(
        ForeignKey("schedules.id", ondelete="CASCADE"), nullable=False
    )
    scheduled_for: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    run_id: Mapped[UUID | None] = mapped_column(ForeignKey("scraping_runs.id", ondelete="SET NULL"))
    reason: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, server_default=text("CURRENT_TIMESTAMP")
    )


class DeadLetterTask(Base):
    __tablename__ = "dead_letter_tasks"
    __table_args__ = (
        UniqueConstraint("run_id", name="uq_dead_letter_run"),
        CheckConstraint("status IN ('open','resolved','replayed')", name="ck_dead_letter_status"),
        Index("ix_dead_letters_status_created", "status", "created_at"),
    )

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid4)
    run_id: Mapped[UUID] = mapped_column(
        ForeignKey("scraping_runs.id", ondelete="RESTRICT"), nullable=False
    )
    execution_attempt_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("execution_attempts.id", ondelete="SET NULL")
    )
    task_id: Mapped[str] = mapped_column(String(200), nullable=False)
    failure_category: Mapped[str] = mapped_column(String(100), nullable=False)
    error_code: Mapped[str] = mapped_column(String(100), nullable=False)
    error_message: Mapped[str] = mapped_column(Text, nullable=False)
    attempt_count: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, server_default=text("CURRENT_TIMESTAMP")
    )
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    replay_run_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("scraping_runs.id", ondelete="SET NULL")
    )


class WorkerHeartbeat(Base):
    __tablename__ = "worker_heartbeats"

    worker_id: Mapped[str] = mapped_column(String(200), primary_key=True)
    hostname: Mapped[str] = mapped_column(String(255), nullable=False)
    queues: Mapped[list[str]] = mapped_column(JSONB, nullable=False)
    concurrency: Mapped[int] = mapped_column(Integer, nullable=False)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    software_version: Mapped[str] = mapped_column(String(50), nullable=False)
