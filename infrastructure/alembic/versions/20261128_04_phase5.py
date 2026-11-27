"""Persist selector profiles, recovery leases, plans and audit events."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "20261128_04"
down_revision = "20261125_03"
branch_labels = None
depends_on = None

ACTIVE = "'queued','analyzing','ai_queued','awaiting_approval','approval_queued','verifying'"


def _id() -> sa.Column:
    return sa.Column("id", sa.Uuid(), primary_key=True)


def _link(name: str, table: str, *, nullable: bool = False, delete: str = "RESTRICT") -> sa.Column:
    return sa.Column(
        name, sa.Uuid(), sa.ForeignKey(f"{table}.id", ondelete=delete), nullable=nullable
    )


def _stamp(name: str, *, nullable: bool = False) -> sa.Column:
    return sa.Column(
        name,
        sa.DateTime(timezone=True),
        nullable=nullable,
        server_default=None if nullable else sa.text("CURRENT_TIMESTAMP"),
    )


def upgrade() -> None:
    op.add_column("scraping_jobs", sa.Column("recovery_policy", postgresql.JSONB()))
    op.add_column("scraping_job_versions", sa.Column("recovery_provenance", postgresql.JSONB()))
    op.add_column("scraping_runs", sa.Column("recovery_diagnostic", postgresql.JSONB()))
    op.create_table(
        "selector_profiles",
        _id(),
        _link("job_version_id", "scraping_job_versions", delete="CASCADE"),
        sa.Column("page_key", sa.String(64), nullable=False),
        sa.Column("structural_fingerprint", sa.String(64), nullable=False),
        sa.Column("historical_profile", postgresql.JSONB(), nullable=False),
        sa.Column("sample_count", sa.Integer(), nullable=False, server_default="1"),
        _stamp("created_at"),
        _stamp("updated_at"),
        sa.UniqueConstraint("job_version_id", "page_key", name="uq_selector_profile_version_page"),
        sa.CheckConstraint("sample_count > 0", name="ck_selector_profile_sample_count"),
    )
    op.create_index("ix_selector_profiles_updated_at", "selector_profiles", ["updated_at"])
    op.create_table(
        "recovery_attempts",
        _id(),
        _link("job_id", "scraping_jobs"),
        _link("original_run_id", "scraping_runs"),
        _link("source_job_version_id", "scraping_job_versions"),
        _link("promoted_job_version_id", "scraping_job_versions", nullable=True),
        _link("rollback_job_version_id", "scraping_job_versions", nullable=True),
        _link("verification_run_id", "scraping_runs", nullable=True),
        sa.Column("selected_candidate_id", sa.Uuid()),
        sa.Column("status", sa.String(24), nullable=False),
        sa.Column("stage", sa.String(16), nullable=False),
        sa.Column("failure_category", sa.String(48), nullable=False),
        sa.Column("diagnostic", postgresql.JSONB(), nullable=False),
        sa.Column("recovery_policy", postgresql.JSONB(), nullable=False),
        sa.Column("summary", postgresql.JSONB()),
        sa.Column("approval_kind", sa.String(16)),
        sa.Column("error_code", sa.String(64)),
        sa.Column("confidence_score", sa.Float()),
        sa.Column(
            "ai_assistance_used", sa.Boolean(), nullable=False, server_default=sa.text("false")
        ),
        sa.Column("generation", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("execution_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("retry_count", sa.Integer(), nullable=False, server_default="0"),
        _stamp("lease_expires_at", nullable=True),
        _stamp("started_at", nullable=True),
        _stamp("completed_at", nullable=True),
        _stamp("created_at"),
        _stamp("updated_at"),
        sa.UniqueConstraint("original_run_id", name="uq_recovery_original_run"),
        sa.UniqueConstraint("verification_run_id", name="uq_recovery_verification_run"),
        sa.CheckConstraint(
            f"status IN ({ACTIVE},'recovered','rejected','failed','rolled_back','cancelled')",
            name="ck_recovery_status",
        ),
        sa.CheckConstraint(
            "generation >= 0 AND execution_count >= 0 AND retry_count >= 0",
            name="ck_recovery_attempt_count",
        ),
    )
    op.create_index(
        "uq_active_recovery_per_job",
        "recovery_attempts",
        ["job_id"],
        unique=True,
        postgresql_where=sa.text(f"status IN ({ACTIVE})"),
    )
    op.create_index("ix_recovery_status_updated", "recovery_attempts", ["status", "updated_at"])
    op.create_index("ix_recovery_job_created", "recovery_attempts", ["job_id", "created_at"])
    op.create_table(
        "recovery_candidates",
        _id(),
        _link("recovery_attempt_id", "recovery_attempts", delete="CASCADE"),
        sa.Column("generation", sa.Integer(), nullable=False),
        sa.Column("generation_method", sa.String(16), nullable=False),
        sa.Column("plan", postgresql.JSONB(), nullable=False),
        sa.Column("validation_score", sa.Float(), nullable=False),
        sa.Column("score_breakdown", postgresql.JSONB(), nullable=False),
        sa.Column("evidence_summary", postgresql.JSONB(), nullable=False),
        _stamp("created_at"),
        sa.CheckConstraint("validation_score BETWEEN 0 AND 1", name="ck_recovery_candidate_score"),
    )
    op.create_index(
        "ix_recovery_candidates_attempt_score",
        "recovery_candidates",
        ["recovery_attempt_id", "validation_score"],
    )
    op.create_foreign_key(
        "fk_recovery_selected_candidate",
        "recovery_attempts",
        "recovery_candidates",
        ["selected_candidate_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_table(
        "recovery_events",
        _id(),
        _link("recovery_attempt_id", "recovery_attempts", delete="CASCADE"),
        sa.Column("event_type", sa.String(40), nullable=False),
        sa.Column("event_metadata", postgresql.JSONB(), nullable=False),
        _stamp("created_at"),
    )
    op.create_index(
        "ix_recovery_event_attempt_created",
        "recovery_events",
        ["recovery_attempt_id", "created_at"],
    )
    op.add_column("task_outbox", sa.Column("recovery_attempt_id", sa.Uuid()))
    op.create_foreign_key(
        "fk_outbox_recovery_attempt",
        "task_outbox",
        "recovery_attempts",
        ["recovery_attempt_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_index("ix_task_outbox_recovery_attempt_id", "task_outbox", ["recovery_attempt_id"])
    op.drop_constraint("ck_outbox_one_target", "task_outbox", type_="check")
    op.create_check_constraint(
        "ck_outbox_one_target",
        "task_outbox",
        "num_nonnulls(run_id, ai_operation_id, recovery_attempt_id) = 1",
    )


def downgrade() -> None:
    op.execute("DELETE FROM task_outbox WHERE recovery_attempt_id IS NOT NULL")
    op.drop_constraint("ck_outbox_one_target", "task_outbox", type_="check")
    op.drop_constraint("fk_outbox_recovery_attempt", "task_outbox", type_="foreignkey")
    op.drop_index("ix_task_outbox_recovery_attempt_id", table_name="task_outbox")
    op.drop_column("task_outbox", "recovery_attempt_id")
    op.create_check_constraint(
        "ck_outbox_one_target", "task_outbox", "num_nonnulls(run_id, ai_operation_id) = 1"
    )
    op.drop_constraint("fk_recovery_selected_candidate", "recovery_attempts", type_="foreignkey")
    op.drop_table("recovery_events")
    op.drop_table("recovery_candidates")
    op.drop_table("recovery_attempts")
    op.drop_table("selector_profiles")
    op.drop_column("scraping_runs", "recovery_diagnostic")
    op.drop_column("scraping_job_versions", "recovery_provenance")
    op.drop_column("scraping_jobs", "recovery_policy")
