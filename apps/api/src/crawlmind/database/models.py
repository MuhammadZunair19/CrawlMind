"""Phase 2 relational model; PostgreSQL is the source of truth."""

import enum
from datetime import UTC, datetime
from typing import Any, ClassVar
from uuid import UUID, uuid4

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
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    PARTIALLY_SUCCEEDED = "partially_succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"


class TriggerType(enum.StrEnum):
    MANUAL = "manual"


class ScrapingJob(Base):
    __tablename__ = "scraping_jobs"

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid4)
    name: Mapped[str] = mapped_column(String(200), nullable=False, index=True)
    description: Mapped[str | None] = mapped_column(Text)
    target_url: Mapped[str] = mapped_column(Text, nullable=False)
    enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    current_version: Mapped[int] = mapped_column(Integer, nullable=False)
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
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, server_default=text("CURRENT_TIMESTAMP")
    )

    job: Mapped[ScrapingJob] = relationship(back_populates="versions")


class ScrapingRun(Base):
    __tablename__ = "scraping_runs"
    __table_args__ = (
        CheckConstraint(
            "status IN ("
            "'pending','running','succeeded','partially_succeeded','failed','cancelled'"
            ")",
            name="ck_scraping_runs_status",
        ),
        CheckConstraint("trigger_type = 'manual'", name="ck_scraping_runs_trigger_type"),
        CheckConstraint(
            "duration_ms IS NULL OR duration_ms >= 0", name="ck_runs_duration_nonnegative"
        ),
        CheckConstraint(
            "pages_processed >= 0 AND records_extracted >= 0 AND "
            "records_inserted >= 0 AND duplicates_skipped >= 0",
            name="ck_runs_counters_nonnegative",
        ),
        Index("ix_runs_job_created", "job_id", "created_at"),
        Index("ix_runs_status_created", "status", "created_at"),
        Index(
            "uq_active_run_per_job",
            "job_id",
            unique=True,
            postgresql_where=text("status IN ('pending','running')"),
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
