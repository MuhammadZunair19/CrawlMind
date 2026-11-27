"""Store durable AI operations and revisioned record embeddings."""

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import Vector
from sqlalchemy.dialects import postgresql

revision = "20261125_03"
down_revision = "20261124_02"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.create_table(
        "ai_operations",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("run_id", sa.Uuid(), sa.ForeignKey("scraping_runs.id", ondelete="CASCADE")),
        sa.Column("job_id", sa.Uuid(), sa.ForeignKey("scraping_jobs.id", ondelete="CASCADE")),
        sa.Column("operation_type", sa.String(24), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("provider", sa.String(32), nullable=False),
        sa.Column("model_identifier", sa.String(160)),
        sa.Column("model_version", sa.String(120)),
        sa.Column("prompt_name", sa.String(40)),
        sa.Column("prompt_version", sa.String(20)),
        sa.Column("correlation_id", sa.String(100), nullable=False),
        sa.Column("request_data", postgresql.JSONB()),
        sa.Column("result", postgresql.JSONB()),
        sa.Column("usage", postgresql.JSONB()),
        sa.Column("validation", postgresql.JSONB()),
        sa.Column("error_code", sa.String(64)),
        sa.Column("error_message", sa.String(300)),
        sa.Column("generation", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True)),
        sa.Column("cancellation_requested_at", sa.DateTime(timezone=True)),
        sa.Column("started_at", sa.DateTime(timezone=True)),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.Column("duration_ms", sa.Integer()),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.CheckConstraint(
            "status IN ('queued','running','succeeded','failed','cancelled')",
            name="ck_ai_operation_status",
        ),
        sa.CheckConstraint(
            "operation_type IN ('schema','selectors','extract','embedding','job_extract')",
            name="ck_ai_operation_type",
        ),
        sa.CheckConstraint("generation >= 0", name="ck_ai_operation_generation"),
    )
    op.create_index("ix_ai_operations_run_id", "ai_operations", ["run_id"])
    op.create_index("ix_ai_operations_job_id", "ai_operations", ["job_id"])
    op.create_index("ix_ai_operation_status_lease", "ai_operations", ["status", "lease_expires_at"])
    op.create_index("ix_ai_operation_created", "ai_operations", ["created_at", "id"])
    op.create_table(
        "record_embeddings",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "record_id",
            sa.Uuid(),
            sa.ForeignKey("extracted_records.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("content_hash", sa.String(64), nullable=False),
        sa.Column("model_identifier", sa.String(160), nullable=False),
        sa.Column("model_version", sa.String(120), nullable=False),
        sa.Column("field_key", sa.String(64), nullable=False),
        sa.Column("fields", postgresql.JSONB(), nullable=False),
        sa.Column("embedding_dimensions", sa.Integer(), nullable=False),
        sa.Column("embedding", Vector(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.UniqueConstraint(
            "record_id",
            "model_identifier",
            "model_version",
            "field_key",
            name="uq_embedding_record_model_fields",
        ),
        sa.CheckConstraint(
            "embedding_dimensions BETWEEN 1 AND 2000 "
            "AND vector_dims(embedding) = embedding_dimensions",
            name="ck_embedding_dimensions",
        ),
    )
    op.create_index("ix_record_embeddings_record_id", "record_embeddings", ["record_id"])
    op.add_column("task_outbox", sa.Column("ai_operation_id", sa.Uuid()))
    op.alter_column("task_outbox", "run_id", nullable=True)
    op.create_foreign_key(
        "fk_outbox_ai_operation",
        "task_outbox",
        "ai_operations",
        ["ai_operation_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_index("ix_task_outbox_ai_operation_id", "task_outbox", ["ai_operation_id"])
    op.create_check_constraint(
        "ck_outbox_one_target", "task_outbox", "num_nonnulls(run_id, ai_operation_id) = 1"
    )


def downgrade() -> None:
    op.execute("DELETE FROM task_outbox WHERE ai_operation_id IS NOT NULL")
    op.drop_constraint("ck_outbox_one_target", "task_outbox", type_="check")
    op.drop_constraint("fk_outbox_ai_operation", "task_outbox", type_="foreignkey")
    op.drop_index("ix_task_outbox_ai_operation_id", table_name="task_outbox")
    op.drop_column("task_outbox", "ai_operation_id")
    op.alter_column("task_outbox", "run_id", nullable=False)
    op.drop_table("record_embeddings")
    op.drop_table("ai_operations")
    # The extension may be shared with unrelated database objects.
