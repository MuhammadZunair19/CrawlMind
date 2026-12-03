"""Workflow, monitoring, output, and delivery persistence."""

from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from crawlmind.database.models import Base, utc_now


class Workflow(Base):
    __tablename__ = "workflows"

    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True, default=uuid4)
    owner_id: Mapped[UUID] = mapped_column(
        Uuid(), ForeignKey("users.id", ondelete="RESTRICT"), index=True
    )
    name: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default="")
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    current_version: Mapped[int] = mapped_column(Integer, default=1)
    revision: Mapped[int] = mapped_column(Integer, default=1)
    layout: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    next_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class WorkflowVersion(Base):
    __tablename__ = "workflow_versions"
    __table_args__ = (
        UniqueConstraint("workflow_id", "version_number", name="uq_workflow_version"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True, default=uuid4)
    workflow_id: Mapped[UUID] = mapped_column(
        Uuid(), ForeignKey("workflows.id", ondelete="RESTRICT"), index=True
    )
    version_number: Mapped[int] = mapped_column(Integer, default=1)
    graph: Mapped[dict[str, Any]] = mapped_column(JSONB)
    graph_hash: Mapped[str] = mapped_column(String(64))
    created_by: Mapped[UUID] = mapped_column(Uuid(), ForeignKey("users.id", ondelete="RESTRICT"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class WorkflowRun(Base):
    __tablename__ = "workflow_runs"
    __table_args__ = (
        UniqueConstraint("workflow_id", "idempotency_key", name="uq_workflow_idempotency"),
        CheckConstraint(
            "status IN ('pending', 'queued', 'running', "
            "'succeeded', 'partially_succeeded', 'failed', 'cancelled')",
            name="ck_workflow_run_status",
        ),
        CheckConstraint("trigger_type IN ('manual', 'scheduled')", name="ck_workflow_run_trigger"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True, default=uuid4)
    workflow_id: Mapped[UUID] = mapped_column(
        Uuid(), ForeignKey("workflows.id", ondelete="RESTRICT"), index=True
    )
    workflow_version_id: Mapped[UUID] = mapped_column(
        Uuid(), ForeignKey("workflow_versions.id", ondelete="RESTRICT")
    )
    owner_id: Mapped[UUID] = mapped_column(
        Uuid(), ForeignKey("users.id", ondelete="RESTRICT"), index=True
    )
    idempotency_key: Mapped[str | None] = mapped_column(String(200))
    trigger_type: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(32), default="pending", index=True)
    deadline_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancellation_requested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class WorkflowNodeRun(Base):
    __tablename__ = "workflow_node_runs"
    __table_args__ = (
        UniqueConstraint("workflow_run_id", "node_id", name="uq_workflow_node_identity"),
        UniqueConstraint("linked_scraping_run_id", name="uq_workflow_node_child"),
        CheckConstraint(
            "status IN ('pending', 'queued', 'running', "
            "'waiting', 'retrying', 'succeeded', 'failed', 'skipped', 'cancelled')",
            name="ck_workflow_node_status",
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True, default=uuid4)
    workflow_run_id: Mapped[UUID] = mapped_column(
        Uuid(), ForeignKey("workflow_runs.id", ondelete="CASCADE"), index=True
    )
    node_id: Mapped[str] = mapped_column(String(64))
    node_type: Mapped[str] = mapped_column(String(40))
    status: Mapped[str] = mapped_column(String(32), default="pending", index=True)
    attempt_count: Mapped[int] = mapped_column(Integer, default=0)
    generation: Mapped[int] = mapped_column(Integer, default=0)
    available_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    queued_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    resolved_job_version_id: Mapped[UUID | None] = mapped_column(
        Uuid(), ForeignKey("scraping_job_versions.id", ondelete="RESTRICT")
    )
    linked_scraping_run_id: Mapped[UUID | None] = mapped_column(
        Uuid(), ForeignKey("scraping_runs.id", ondelete="RESTRICT"), index=True
    )
    input_reference: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    output: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    error_code: Mapped[str | None] = mapped_column(String(80))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class WorkflowEvent(Base):
    __tablename__ = "workflow_events"

    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True, default=uuid4)
    workflow_run_id: Mapped[UUID] = mapped_column(
        Uuid(), ForeignKey("workflow_runs.id", ondelete="CASCADE"), index=True
    )
    node_run_id: Mapped[UUID | None] = mapped_column(
        Uuid(), ForeignKey("workflow_node_runs.id", ondelete="CASCADE")
    )
    event_type: Mapped[str] = mapped_column(String(48))
    detail: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class WorkflowOccurrence(Base):
    __tablename__ = "workflow_occurrences"
    __table_args__ = (
        UniqueConstraint("workflow_id", "scheduled_for", name="uq_workflow_occurrence"),
        CheckConstraint(
            "status IN ('created', 'skipped', 'coalesced')", name="ck_workflow_occurrence_status"
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True, default=uuid4)
    workflow_id: Mapped[UUID] = mapped_column(
        Uuid(), ForeignKey("workflows.id", ondelete="RESTRICT"), index=True
    )
    run_id: Mapped[UUID | None] = mapped_column(
        Uuid(), ForeignKey("workflow_runs.id", ondelete="RESTRICT")
    )
    scheduled_for: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(32), default="created", index=True)
    reason: Mapped[str | None] = mapped_column(String(80))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class WorkflowArtifact(Base):
    __tablename__ = "workflow_artifacts"
    __table_args__ = (
        UniqueConstraint("node_run_id", name="uq_workflow_artifact_node"),
        CheckConstraint("format IN ('csv', 'json')", name="ck_workflow_artifact_format"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True, default=uuid4)
    node_run_id: Mapped[UUID] = mapped_column(
        Uuid(), ForeignKey("workflow_node_runs.id", ondelete="CASCADE")
    )
    format: Mapped[str] = mapped_column(String(12))
    content: Mapped[bytes] = mapped_column(LargeBinary)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class MonitoringRule(Base):
    __tablename__ = "monitoring_rules"

    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True, default=uuid4)
    owner_id: Mapped[UUID] = mapped_column(
        Uuid(), ForeignKey("users.id", ondelete="RESTRICT"), index=True
    )
    job_id: Mapped[UUID] = mapped_column(
        Uuid(), ForeignKey("scraping_jobs.id", ondelete="RESTRICT"), index=True
    )
    rule: Mapped[dict[str, Any]] = mapped_column(JSONB)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class MonitoringBaseline(Base):
    __tablename__ = "monitoring_baselines"
    __table_args__ = (
        UniqueConstraint(
            "workflow_version_id", "node_id", "job_version_id", name="uq_monitoring_baseline"
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True, default=uuid4)
    workflow_version_id: Mapped[UUID] = mapped_column(
        Uuid(), ForeignKey("workflow_versions.id", ondelete="RESTRICT"), index=True
    )
    node_id: Mapped[str] = mapped_column(String(64))
    job_version_id: Mapped[UUID] = mapped_column(
        Uuid(), ForeignKey("scraping_job_versions.id", ondelete="RESTRICT")
    )
    source_run_id: Mapped[UUID] = mapped_column(
        Uuid(), ForeignKey("scraping_runs.id", ondelete="RESTRICT")
    )
    complete_scope: Mapped[bool] = mapped_column(Boolean)
    checked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class ChangeEvent(Base):
    __tablename__ = "change_events"
    __table_args__ = (
        UniqueConstraint("event_hash", name="uq_workflow_change_hash"),
        CheckConstraint(
            "change_type IN ('added', 'modified', 'removed')", name="ck_workflow_change_type"
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True, default=uuid4)
    owner_id: Mapped[UUID] = mapped_column(
        Uuid(), ForeignKey("users.id", ondelete="RESTRICT"), index=True
    )
    job_id: Mapped[UUID] = mapped_column(
        Uuid(), ForeignKey("scraping_jobs.id", ondelete="RESTRICT"), index=True
    )
    source_run_id: Mapped[UUID] = mapped_column(
        Uuid(), ForeignKey("scraping_runs.id", ondelete="RESTRICT"), index=True
    )
    previous_run_id: Mapped[UUID] = mapped_column(
        Uuid(), ForeignKey("scraping_runs.id", ondelete="RESTRICT")
    )
    node_run_id: Mapped[UUID] = mapped_column(
        Uuid(), ForeignKey("workflow_node_runs.id", ondelete="RESTRICT"), index=True
    )
    record_id: Mapped[UUID] = mapped_column(
        Uuid(), ForeignKey("extracted_records.id", ondelete="RESTRICT")
    )
    field: Mapped[str | None] = mapped_column(String(64))
    change_type: Mapped[str] = mapped_column(String(20))
    event_hash: Mapped[str] = mapped_column(String(64))
    detail: Mapped[dict[str, Any]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class NotificationChannel(Base):
    __tablename__ = "notification_channels"
    __table_args__ = (
        CheckConstraint(
            "channel_type IN ('in_app', 'webhook', 'discord', 'telegram', 'smtp')",
            name="ck_workflow_channel_type",
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True, default=uuid4)
    owner_id: Mapped[UUID] = mapped_column(
        Uuid(), ForeignKey("users.id", ondelete="RESTRICT"), index=True
    )
    name: Mapped[str] = mapped_column(String(200))
    channel_type: Mapped[str] = mapped_column(String(16))
    encrypted_configuration: Mapped[str | None] = mapped_column(Text)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class NotificationDelivery(Base):
    __tablename__ = "notification_deliveries"
    __table_args__ = (
        UniqueConstraint("node_run_id", name="uq_workflow_notification_node"),
        CheckConstraint(
            "status IN ('pending', 'sending', 'delivered', "
            "'retrying', 'failed', 'cancelled', 'outcome_unknown')",
            name="ck_workflow_delivery_status",
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True, default=uuid4)
    owner_id: Mapped[UUID] = mapped_column(
        Uuid(), ForeignKey("users.id", ondelete="RESTRICT"), index=True
    )
    channel_id: Mapped[UUID | None] = mapped_column(
        Uuid(), ForeignKey("notification_channels.id", ondelete="RESTRICT"), index=True
    )
    job_id: Mapped[UUID | None] = mapped_column(
        Uuid(), ForeignKey("scraping_jobs.id", ondelete="RESTRICT"), index=True
    )
    node_run_id: Mapped[UUID | None] = mapped_column(
        Uuid(), ForeignKey("workflow_node_runs.id", ondelete="RESTRICT")
    )
    provider: Mapped[str] = mapped_column(String(16))
    message: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(32), default="pending", index=True)
    attempt_count: Mapped[int] = mapped_column(Integer, default=0)
    generation: Mapped[int] = mapped_column(Integer, default=0)
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    available_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error_code: Mapped[str | None] = mapped_column(String(80))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
