"""Persist workflow DAGs, executions, and optional notification delivery."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "20261202_06"
down_revision = "20261202_05"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "workflows",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "owner_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
        ),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("description", sa.Text, nullable=False),
        sa.Column("enabled", sa.Boolean, nullable=False),
        sa.Column("current_version", sa.Integer, nullable=False),
        sa.Column("revision", sa.Integer, nullable=False),
        sa.Column("layout", JSONB, nullable=False),
        sa.Column("next_run_at", sa.DateTime(timezone=True)),
        sa.Column("archived_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_workflows_owner_id", "workflows", ["owner_id"])
    op.create_index("ix_workflows_next_run_at", "workflows", ["next_run_at"])
    op.create_table(
        "workflow_versions",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "workflow_id",
            sa.Uuid(),
            sa.ForeignKey("workflows.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("version_number", sa.Integer, nullable=False),
        sa.Column("graph", JSONB, nullable=False),
        sa.Column("graph_hash", sa.String(64), nullable=False),
        sa.Column(
            "created_by", sa.Uuid(), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("workflow_id", "version_number", name="uq_workflow_version"),
    )
    op.create_index("ix_workflow_versions_workflow_id", "workflow_versions", ["workflow_id"])
    op.create_table(
        "workflow_runs",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "workflow_id",
            sa.Uuid(),
            sa.ForeignKey("workflows.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "workflow_version_id",
            sa.Uuid(),
            sa.ForeignKey("workflow_versions.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "owner_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
        ),
        sa.Column("idempotency_key", sa.String(200)),
        sa.Column("trigger_type", sa.String(16), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("deadline_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True)),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.Column("cancellation_requested_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("workflow_id", "idempotency_key", name="uq_workflow_idempotency"),
        sa.CheckConstraint(
            "status IN ('pending', 'queued', 'running', "
            "'succeeded', 'partially_succeeded', 'failed', 'cancelled')",
            name="ck_workflow_run_status",
        ),
        sa.CheckConstraint(
            "trigger_type IN ('manual', 'scheduled')", name="ck_workflow_run_trigger"
        ),
    )
    op.create_index("ix_workflow_runs_workflow_id", "workflow_runs", ["workflow_id"])
    op.create_index("ix_workflow_runs_owner_id", "workflow_runs", ["owner_id"])
    op.create_index("ix_workflow_runs_status", "workflow_runs", ["status"])
    op.create_table(
        "workflow_node_runs",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "workflow_run_id",
            sa.Uuid(),
            sa.ForeignKey("workflow_runs.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("node_id", sa.String(64), nullable=False),
        sa.Column("node_type", sa.String(40), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("attempt_count", sa.Integer, nullable=False),
        sa.Column("generation", sa.Integer, nullable=False),
        sa.Column("available_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True)),
        sa.Column("started_at", sa.DateTime(timezone=True)),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.Column("queued_at", sa.DateTime(timezone=True)),
        sa.Column(
            "resolved_job_version_id",
            sa.Uuid(),
            sa.ForeignKey("scraping_job_versions.id", ondelete="RESTRICT"),
        ),
        sa.Column(
            "linked_scraping_run_id",
            sa.Uuid(),
            sa.ForeignKey("scraping_runs.id", ondelete="RESTRICT"),
        ),
        sa.Column("input_reference", JSONB),
        sa.Column("output", JSONB),
        sa.Column("error_code", sa.String(80)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("workflow_run_id", "node_id", name="uq_workflow_node_identity"),
        sa.UniqueConstraint("linked_scraping_run_id", name="uq_workflow_node_child"),
        sa.CheckConstraint(
            "status IN ('pending', 'queued', 'running', "
            "'waiting', 'retrying', 'succeeded', 'failed', 'skipped', 'cancelled')",
            name="ck_workflow_node_status",
        ),
    )
    op.create_index(
        "ix_workflow_node_runs_workflow_run_id", "workflow_node_runs", ["workflow_run_id"]
    )
    op.create_index("ix_workflow_node_runs_status", "workflow_node_runs", ["status"])
    op.create_index(
        "ix_workflow_node_runs_linked_scraping_run_id",
        "workflow_node_runs",
        ["linked_scraping_run_id"],
    )
    op.create_table(
        "workflow_events",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "workflow_run_id",
            sa.Uuid(),
            sa.ForeignKey("workflow_runs.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "node_run_id", sa.Uuid(), sa.ForeignKey("workflow_node_runs.id", ondelete="CASCADE")
        ),
        sa.Column("event_type", sa.String(48), nullable=False),
        sa.Column("detail", JSONB, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_workflow_events_workflow_run_id", "workflow_events", ["workflow_run_id"])
    op.create_table(
        "workflow_occurrences",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "workflow_id",
            sa.Uuid(),
            sa.ForeignKey("workflows.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("run_id", sa.Uuid(), sa.ForeignKey("workflow_runs.id", ondelete="RESTRICT")),
        sa.Column("scheduled_for", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("reason", sa.String(80)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("workflow_id", "scheduled_for", name="uq_workflow_occurrence"),
        sa.CheckConstraint(
            "status IN ('created', 'skipped', 'coalesced')", name="ck_workflow_occurrence_status"
        ),
    )
    op.create_index("ix_workflow_occurrences_workflow_id", "workflow_occurrences", ["workflow_id"])
    op.create_index("ix_workflow_occurrences_status", "workflow_occurrences", ["status"])
    op.create_table(
        "workflow_artifacts",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "node_run_id",
            sa.Uuid(),
            sa.ForeignKey("workflow_node_runs.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("format", sa.String(12), nullable=False),
        sa.Column("content", sa.LargeBinary, nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("node_run_id", name="uq_workflow_artifact_node"),
        sa.CheckConstraint("format IN ('csv', 'json')", name="ck_workflow_artifact_format"),
    )
    op.create_index("ix_workflow_artifacts_expires_at", "workflow_artifacts", ["expires_at"])
    op.create_table(
        "monitoring_rules",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "owner_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
        ),
        sa.Column(
            "job_id",
            sa.Uuid(),
            sa.ForeignKey("scraping_jobs.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("rule", JSONB, nullable=False),
        sa.Column("enabled", sa.Boolean, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_monitoring_rules_owner_id", "monitoring_rules", ["owner_id"])
    op.create_index("ix_monitoring_rules_job_id", "monitoring_rules", ["job_id"])
    op.create_table(
        "monitoring_baselines",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "workflow_version_id",
            sa.Uuid(),
            sa.ForeignKey("workflow_versions.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("node_id", sa.String(64), nullable=False),
        sa.Column(
            "job_version_id",
            sa.Uuid(),
            sa.ForeignKey("scraping_job_versions.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "source_run_id",
            sa.Uuid(),
            sa.ForeignKey("scraping_runs.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("complete_scope", sa.Boolean, nullable=False),
        sa.Column("checked_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint(
            "workflow_version_id", "node_id", "job_version_id", name="uq_monitoring_baseline"
        ),
    )
    op.create_index(
        "ix_monitoring_baselines_workflow_version_id",
        "monitoring_baselines",
        ["workflow_version_id"],
    )
    op.create_table(
        "change_events",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "owner_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
        ),
        sa.Column(
            "job_id",
            sa.Uuid(),
            sa.ForeignKey("scraping_jobs.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "source_run_id",
            sa.Uuid(),
            sa.ForeignKey("scraping_runs.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "previous_run_id",
            sa.Uuid(),
            sa.ForeignKey("scraping_runs.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "node_run_id",
            sa.Uuid(),
            sa.ForeignKey("workflow_node_runs.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "record_id",
            sa.Uuid(),
            sa.ForeignKey("extracted_records.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("field", sa.String(64)),
        sa.Column("change_type", sa.String(20), nullable=False),
        sa.Column("event_hash", sa.String(64), nullable=False),
        sa.Column("detail", JSONB, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("event_hash", name="uq_workflow_change_hash"),
        sa.CheckConstraint(
            "change_type IN ('added', 'modified', 'removed')", name="ck_workflow_change_type"
        ),
    )
    op.create_index("ix_change_events_owner_id", "change_events", ["owner_id"])
    op.create_index("ix_change_events_job_id", "change_events", ["job_id"])
    op.create_index("ix_change_events_source_run_id", "change_events", ["source_run_id"])
    op.create_index("ix_change_events_node_run_id", "change_events", ["node_run_id"])
    op.create_table(
        "notification_channels",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "owner_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
        ),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("channel_type", sa.String(16), nullable=False),
        sa.Column("encrypted_configuration", sa.Text),
        sa.Column("enabled", sa.Boolean, nullable=False),
        sa.Column("archived_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "channel_type IN ('in_app', 'webhook', 'discord', 'telegram', 'smtp')",
            name="ck_workflow_channel_type",
        ),
    )
    op.create_index("ix_notification_channels_owner_id", "notification_channels", ["owner_id"])
    op.create_table(
        "notification_deliveries",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "owner_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
        ),
        sa.Column(
            "channel_id", sa.Uuid(), sa.ForeignKey("notification_channels.id", ondelete="RESTRICT")
        ),
        sa.Column("job_id", sa.Uuid(), sa.ForeignKey("scraping_jobs.id", ondelete="RESTRICT")),
        sa.Column(
            "node_run_id", sa.Uuid(), sa.ForeignKey("workflow_node_runs.id", ondelete="RESTRICT")
        ),
        sa.Column("provider", sa.String(16), nullable=False),
        sa.Column("message", sa.Text, nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("attempt_count", sa.Integer, nullable=False),
        sa.Column("generation", sa.Integer, nullable=False),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True)),
        sa.Column("available_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("delivered_at", sa.DateTime(timezone=True)),
        sa.Column("error_code", sa.String(80)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("node_run_id", name="uq_workflow_notification_node"),
        sa.CheckConstraint(
            "status IN ('pending', 'sending', 'delivered', "
            "'retrying', 'failed', 'cancelled', 'outcome_unknown')",
            name="ck_workflow_delivery_status",
        ),
    )
    op.create_index("ix_notification_deliveries_owner_id", "notification_deliveries", ["owner_id"])
    op.create_index(
        "ix_notification_deliveries_channel_id", "notification_deliveries", ["channel_id"]
    )
    op.create_index("ix_notification_deliveries_status", "notification_deliveries", ["status"])
    op.create_index("ix_notification_deliveries_job_id", "notification_deliveries", ["job_id"])
    op.execute("""
        CREATE TRIGGER workflow_versions_immutable
        BEFORE UPDATE OR DELETE ON workflow_versions
        FOR EACH ROW EXECUTE FUNCTION crawlmind_prevent_job_version_mutation()
    """)
    op.execute("""
        CREATE TRIGGER preserve_owner BEFORE UPDATE OF owner_id ON workflows
        FOR EACH ROW EXECUTE FUNCTION crawlmind_preserve_owner()
    """)
    for column, table in (
        ("workflow_node_run_id", "workflow_node_runs"),
        ("notification_delivery_id", "notification_deliveries"),
    ):
        op.add_column("task_outbox", sa.Column(column, sa.Uuid()))
        op.create_foreign_key(
            f"fk_outbox_{column}", "task_outbox", table, [column], ["id"], ondelete="CASCADE"
        )
        op.create_index(f"ix_task_outbox_{column}", "task_outbox", [column])
    op.drop_constraint("ck_outbox_one_target", "task_outbox", type_="check")
    op.create_check_constraint(
        "ck_outbox_one_target",
        "task_outbox",
        "num_nonnulls(run_id, ai_operation_id, recovery_attempt_id, "
        "workflow_node_run_id, notification_delivery_id) = 1",
    )


def downgrade() -> None:
    op.execute(
        "DELETE FROM task_outbox WHERE workflow_node_run_id IS NOT NULL "
        "OR notification_delivery_id IS NOT NULL"
    )
    op.drop_constraint("ck_outbox_one_target", "task_outbox", type_="check")
    for column in ("notification_delivery_id", "workflow_node_run_id"):
        op.drop_index(f"ix_task_outbox_{column}", table_name="task_outbox")
        op.drop_constraint(f"fk_outbox_{column}", "task_outbox", type_="foreignkey")
        op.drop_column("task_outbox", column)
    op.create_check_constraint(
        "ck_outbox_one_target",
        "task_outbox",
        "num_nonnulls(run_id, ai_operation_id, recovery_attempt_id) = 1",
    )
    op.drop_table("notification_deliveries")
    op.drop_table("notification_channels")
    op.drop_table("change_events")
    op.drop_table("monitoring_baselines")
    op.drop_table("monitoring_rules")
    op.drop_table("workflow_artifacts")
    op.drop_table("workflow_occurrences")
    op.drop_table("workflow_events")
    op.drop_table("workflow_node_runs")
    op.drop_table("workflow_runs")
    op.drop_table("workflow_versions")
    op.drop_table("workflows")
