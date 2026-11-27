"""Add Phase 3 distributed execution and scheduling state.

Revision ID: 20261124_02
Revises: 20261124_01
"""

# ruff: noqa: E501

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20261124_02"
down_revision: str | None = "20261124_01"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("DROP TRIGGER scraping_runs_validate_transition ON scraping_runs")
    op.execute("DROP FUNCTION crawlmind_validate_run_transition")
    op.drop_index("uq_active_run_per_job", table_name="scraping_runs")
    op.drop_constraint("ck_scraping_runs_status", "scraping_runs", type_="check")
    op.drop_constraint("ck_scraping_runs_trigger_type", "scraping_runs", type_="check")
    columns = [
        sa.Column("queued_at", sa.DateTime(timezone=True)),
        sa.Column("cancellation_requested_at", sa.DateTime(timezone=True)),
        sa.Column("idempotency_key", sa.String(200)),
        sa.Column("submission_fingerprint", sa.String(64)),
        sa.Column("retry_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("maximum_attempts", sa.Integer(), server_default="1", nullable=False),
        sa.Column("active_attempt_id", postgresql.UUID(as_uuid=True)),
        sa.Column("execution_generation", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("retry_reason", sa.Text()),
        sa.Column("next_retry_at", sa.DateTime(timezone=True)),
    ]
    for column in columns:
        op.add_column("scraping_runs", column)
    op.create_check_constraint(
        "ck_scraping_runs_status",
        "scraping_runs",
        "status IN ('pending','queued','running','retrying','succeeded',"
        "'partially_succeeded','failed','cancelled')",
    )
    op.create_check_constraint(
        "ck_scraping_runs_trigger_type",
        "scraping_runs",
        "trigger_type IN ('manual','async','scheduled','replay')",
    )
    op.create_check_constraint(
        "ck_runs_retry_bounds",
        "scraping_runs",
        "retry_count >= 0 AND maximum_attempts > 0 AND execution_generation >= 0",
    )
    op.create_index(
        "uq_runs_job_idempotency_key",
        "scraping_runs",
        ["job_id", "idempotency_key"],
        unique=True,
        postgresql_where=sa.text("idempotency_key IS NOT NULL"),
    )
    op.create_index(
        "uq_active_run_per_job",
        "scraping_runs",
        ["job_id"],
        unique=True,
        postgresql_where=sa.text("status IN ('pending','queued','running','retrying')"),
    )

    op.create_table(
        "execution_attempts",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("run_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("attempt_number", sa.Integer(), nullable=False),
        sa.Column("task_id", sa.String(200), nullable=False),
        sa.Column("worker_id", sa.String(200), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("fencing_token", sa.BigInteger(), nullable=False),
        sa.Column("error_code", sa.String(100)),
        sa.Column("error_message", sa.Text()),
        sa.Column("retryable", sa.Boolean()),
        sa.Column("duration_ms", sa.BigInteger()),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.CheckConstraint("attempt_number > 0", name="ck_attempt_number_positive"),
        sa.CheckConstraint("fencing_token > 0", name="ck_attempt_fencing_positive"),
        sa.CheckConstraint(
            "status IN ('running','succeeded','failed','cancelled','lost')",
            name="ck_execution_attempt_status",
        ),
        sa.ForeignKeyConstraint(["run_id"], ["scraping_runs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("run_id", "attempt_number", name="uq_attempt_run_number"),
        sa.UniqueConstraint("task_id", name="uq_attempt_task_id"),
    )
    op.create_index("ix_attempts_run_created", "execution_attempts", ["run_id", "created_at"])
    op.create_index("ix_attempts_lease", "execution_attempts", ["status", "lease_expires_at"])
    op.create_foreign_key(
        "fk_runs_active_attempt",
        "scraping_runs",
        "execution_attempts",
        ["active_attempt_id"],
        ["id"],
        ondelete="SET NULL",
        use_alter=True,
    )

    op.create_table(
        "task_outbox",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("run_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("event_key", sa.String(250), nullable=False),
        sa.Column("event_type", sa.String(100), nullable=False),
        sa.Column("payload", postgresql.JSONB(), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("available_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("published_at", sa.DateTime(timezone=True)),
        sa.Column("claimed_at", sa.DateTime(timezone=True)),
        sa.Column("publish_attempts", sa.Integer(), server_default="0", nullable=False),
        sa.Column("last_error", sa.Text()),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "status IN ('pending','publishing','published','failed')", name="ck_task_outbox_status"
        ),
        sa.ForeignKeyConstraint(["run_id"], ["scraping_runs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("event_key", name="uq_outbox_event_key"),
    )
    op.create_index("ix_outbox_dispatch", "task_outbox", ["status", "available_at", "created_at"])

    op.create_table(
        "schedules",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("job_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("cron_expression", sa.String(100), nullable=False),
        sa.Column("timezone", sa.String(100), nullable=False),
        sa.Column("enabled", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("overlap_policy", sa.String(20), nullable=False),
        sa.Column("misfire_policy", sa.String(20), nullable=False),
        sa.Column("misfire_grace_seconds", sa.Integer(), server_default="300", nullable=False),
        sa.Column("next_run_at", sa.DateTime(timezone=True)),
        sa.Column("last_run_at", sa.DateTime(timezone=True)),
        sa.Column("last_run_id", postgresql.UUID(as_uuid=True)),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column("archived_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint("overlap_policy IN ('skip')", name="ck_schedule_overlap_policy"),
        sa.CheckConstraint(
            "misfire_policy IN ('skip','coalesce')", name="ck_schedule_misfire_policy"
        ),
        sa.CheckConstraint("misfire_grace_seconds >= 0", name="ck_schedule_misfire_grace"),
        sa.ForeignKeyConstraint(["job_id"], ["scraping_jobs.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["last_run_id"], ["scraping_runs.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_schedules_due", "schedules", ["enabled", "next_run_at"])
    op.create_index("ix_schedules_job_archived", "schedules", ["job_id", "archived_at"])
    op.create_table(
        "schedule_occurrences",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("schedule_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("scheduled_for", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("run_id", postgresql.UUID(as_uuid=True)),
        sa.Column("reason", sa.Text()),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "status IN ('created','skipped','coalesced','failed')",
            name="ck_schedule_occurrence_status",
        ),
        sa.ForeignKeyConstraint(["run_id"], ["scraping_runs.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["schedule_id"], ["schedules.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("schedule_id", "scheduled_for", name="uq_schedule_occurrence"),
    )
    op.create_index(
        "ix_occurrences_schedule_created", "schedule_occurrences", ["schedule_id", "created_at"]
    )

    op.create_table(
        "dead_letter_tasks",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("run_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("execution_attempt_id", postgresql.UUID(as_uuid=True)),
        sa.Column("task_id", sa.String(200), nullable=False),
        sa.Column("failure_category", sa.String(100), nullable=False),
        sa.Column("error_code", sa.String(100), nullable=False),
        sa.Column("error_message", sa.Text(), nullable=False),
        sa.Column("attempt_count", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column("resolved_at", sa.DateTime(timezone=True)),
        sa.Column("replay_run_id", postgresql.UUID(as_uuid=True)),
        sa.CheckConstraint(
            "status IN ('open','resolved','replayed')", name="ck_dead_letter_status"
        ),
        sa.ForeignKeyConstraint(
            ["execution_attempt_id"], ["execution_attempts.id"], ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(["replay_run_id"], ["scraping_runs.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["run_id"], ["scraping_runs.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("run_id", name="uq_dead_letter_run"),
    )
    op.create_index("ix_dead_letters_status_created", "dead_letter_tasks", ["status", "created_at"])

    op.create_table(
        "worker_heartbeats",
        sa.Column("worker_id", sa.String(200), nullable=False),
        sa.Column("hostname", sa.String(255), nullable=False),
        sa.Column("queues", postgresql.JSONB(), nullable=False),
        sa.Column("concurrency", sa.Integer(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("software_version", sa.String(50), nullable=False),
        sa.PrimaryKeyConstraint("worker_id"),
    )

    op.execute(
        """
        CREATE FUNCTION crawlmind_validate_run_transition() RETURNS trigger AS $$
        BEGIN
          IF OLD.status = NEW.status THEN RETURN NEW; END IF;
          IF OLD.status = 'pending' AND NEW.status IN ('queued','running','failed','cancelled') THEN RETURN NEW; END IF;
          IF OLD.status = 'queued' AND NEW.status IN ('running','failed','cancelled') THEN RETURN NEW; END IF;
          IF OLD.status = 'running' AND NEW.status IN ('retrying','succeeded','partially_succeeded','failed','cancelled') THEN RETURN NEW; END IF;
          IF OLD.status = 'retrying' AND NEW.status IN ('queued','running','failed','cancelled') THEN RETURN NEW; END IF;
          RAISE EXCEPTION 'invalid scraping run status transition from % to %', OLD.status, NEW.status;
        END;
        $$ LANGUAGE plpgsql
        """
    )
    op.execute(
        "CREATE TRIGGER scraping_runs_validate_transition BEFORE UPDATE OF status ON scraping_runs "
        "FOR EACH ROW EXECUTE FUNCTION crawlmind_validate_run_transition()"
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER scraping_runs_validate_transition ON scraping_runs")
    op.execute("DROP FUNCTION crawlmind_validate_run_transition")
    op.drop_table("worker_heartbeats")
    op.drop_index("ix_dead_letters_status_created", table_name="dead_letter_tasks")
    op.drop_table("dead_letter_tasks")
    op.drop_index("ix_occurrences_schedule_created", table_name="schedule_occurrences")
    op.drop_table("schedule_occurrences")
    op.drop_index("ix_schedules_job_archived", table_name="schedules")
    op.drop_index("ix_schedules_due", table_name="schedules")
    op.drop_table("schedules")
    op.drop_index("ix_outbox_dispatch", table_name="task_outbox")
    op.drop_table("task_outbox")
    op.drop_constraint("fk_runs_active_attempt", "scraping_runs", type_="foreignkey")
    op.drop_index("ix_attempts_lease", table_name="execution_attempts")
    op.drop_index("ix_attempts_run_created", table_name="execution_attempts")
    op.drop_table("execution_attempts")
    op.drop_index("uq_active_run_per_job", table_name="scraping_runs")
    op.drop_index("uq_runs_job_idempotency_key", table_name="scraping_runs")
    op.drop_constraint("ck_runs_retry_bounds", "scraping_runs", type_="check")
    op.drop_constraint("ck_scraping_runs_trigger_type", "scraping_runs", type_="check")
    op.drop_constraint("ck_scraping_runs_status", "scraping_runs", type_="check")
    # Phase 2 cannot represent distributed trigger/status values. An explicit rollback retains
    # run/result rows but maps their operational Phase 3 metadata to the closest Phase 2 values.
    op.execute("UPDATE scraping_runs SET status = 'pending' WHERE status IN ('queued', 'retrying')")
    op.execute("UPDATE scraping_runs SET trigger_type = 'manual' WHERE trigger_type <> 'manual'")
    for name in [
        "next_retry_at",
        "retry_reason",
        "execution_generation",
        "active_attempt_id",
        "maximum_attempts",
        "retry_count",
        "submission_fingerprint",
        "idempotency_key",
        "cancellation_requested_at",
        "queued_at",
    ]:
        op.drop_column("scraping_runs", name)
    op.create_check_constraint(
        "ck_scraping_runs_status",
        "scraping_runs",
        "status IN ('pending','running','succeeded','partially_succeeded','failed','cancelled')",
    )
    op.create_check_constraint(
        "ck_scraping_runs_trigger_type", "scraping_runs", "trigger_type = 'manual'"
    )
    op.create_index(
        "uq_active_run_per_job",
        "scraping_runs",
        ["job_id"],
        unique=True,
        postgresql_where=sa.text("status IN ('pending','running')"),
    )
    op.execute(
        """
        CREATE FUNCTION crawlmind_validate_run_transition() RETURNS trigger AS $$
        BEGIN
          IF OLD.status = NEW.status THEN RETURN NEW; END IF;
          IF OLD.status = 'pending' AND NEW.status IN ('running','failed','cancelled') THEN RETURN NEW; END IF;
          IF OLD.status = 'running' AND NEW.status IN ('succeeded','partially_succeeded','failed','cancelled') THEN RETURN NEW; END IF;
          RAISE EXCEPTION 'invalid scraping run status transition from % to %', OLD.status, NEW.status;
        END;
        $$ LANGUAGE plpgsql
        """
    )
    op.execute(
        "CREATE TRIGGER scraping_runs_validate_transition BEFORE UPDATE OF status ON scraping_runs "
        "FOR EACH ROW EXECUTE FUNCTION crawlmind_validate_run_transition()"
    )
