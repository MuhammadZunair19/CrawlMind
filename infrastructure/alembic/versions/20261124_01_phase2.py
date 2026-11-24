"""Create Phase 2 job, run, record, and observation tables.

Revision ID: 20261124_01
Revises: none
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20261124_01"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "scraping_jobs",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("target_url", sa.Text(), nullable=False),
        sa.Column("enabled", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("current_version", sa.Integer(), nullable=False),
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
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_scraping_jobs_name", "scraping_jobs", ["name"])
    op.create_index("ix_scraping_jobs_archived_at", "scraping_jobs", ["archived_at"])
    op.create_table(
        "scraping_job_versions",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("job_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("version_number", sa.Integer(), nullable=False),
        sa.Column("configuration", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("extraction_schema", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("configuration_hash", sa.String(64), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.CheckConstraint("version_number > 0", name="ck_job_version_positive"),
        sa.ForeignKeyConstraint(["job_id"], ["scraping_jobs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("job_id", "version_number", name="uq_job_version_number"),
    )
    op.create_index(
        "ix_job_versions_job_created", "scraping_job_versions", ["job_id", "created_at"]
    )
    op.execute(
        """
        CREATE FUNCTION crawlmind_prevent_job_version_mutation() RETURNS trigger AS $$
        BEGIN
          RAISE EXCEPTION 'scraping job versions are immutable';
        END;
        $$ LANGUAGE plpgsql
        """
    )
    op.execute(
        """
        CREATE TRIGGER scraping_job_versions_immutable
        BEFORE UPDATE OR DELETE ON scraping_job_versions
        FOR EACH ROW EXECUTE FUNCTION crawlmind_prevent_job_version_mutation()
        """
    )
    op.create_table(
        "scraping_runs",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("job_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("job_version_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("trigger_type", sa.String(20), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("duration_ms", sa.BigInteger(), nullable=True),
        sa.Column("pages_processed", sa.Integer(), server_default="0", nullable=False),
        sa.Column("records_extracted", sa.Integer(), server_default="0", nullable=False),
        sa.Column("records_inserted", sa.Integer(), server_default="0", nullable=False),
        sa.Column("duplicates_skipped", sa.Integer(), server_default="0", nullable=False),
        sa.Column("error_code", sa.String(100), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("correlation_id", sa.String(100), nullable=False),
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
            "status IN ("
            "'pending','running','succeeded','partially_succeeded','failed','cancelled'"
            ")",
            name="ck_scraping_runs_status",
        ),
        sa.CheckConstraint("trigger_type = 'manual'", name="ck_scraping_runs_trigger_type"),
        sa.CheckConstraint(
            "duration_ms IS NULL OR duration_ms >= 0", name="ck_runs_duration_nonnegative"
        ),
        sa.CheckConstraint(
            "pages_processed >= 0 AND records_extracted >= 0 AND "
            "records_inserted >= 0 AND duplicates_skipped >= 0",
            name="ck_runs_counters_nonnegative",
        ),
        sa.ForeignKeyConstraint(["job_id"], ["scraping_jobs.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["job_version_id"], ["scraping_job_versions.id"], ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_runs_job_created", "scraping_runs", ["job_id", "created_at"])
    op.create_index("ix_runs_status_created", "scraping_runs", ["status", "created_at"])
    op.create_index("ix_scraping_runs_correlation_id", "scraping_runs", ["correlation_id"])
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
          IF OLD.status = 'pending' AND NEW.status IN ('running','failed','cancelled') THEN
            RETURN NEW;
          END IF;
          IF OLD.status = 'running' AND NEW.status IN
             ('succeeded','partially_succeeded','failed','cancelled') THEN
            RETURN NEW;
          END IF;
          RAISE EXCEPTION 'invalid scraping run status transition from % to %',
            OLD.status, NEW.status;
        END;
        $$ LANGUAGE plpgsql
        """
    )
    op.execute(
        """
        CREATE TRIGGER scraping_runs_validate_transition
        BEFORE UPDATE OF status ON scraping_runs
        FOR EACH ROW EXECUTE FUNCTION crawlmind_validate_run_transition()
        """
    )
    op.create_table(
        "extracted_records",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("job_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("first_seen_run_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("last_seen_run_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("source_url", sa.Text(), nullable=False),
        sa.Column("canonical_source_url", sa.Text(), nullable=False),
        sa.Column("record_key", sa.String(64), nullable=False),
        sa.Column("content_hash", sa.String(64), nullable=False),
        sa.Column("data", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("extraction_evidence", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("schema_version", sa.Integer(), nullable=False),
        sa.Column(
            "first_seen_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column(
            "last_seen_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["first_seen_run_id"], ["scraping_runs.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["job_id"], ["scraping_jobs.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["last_seen_run_id"], ["scraping_runs.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("job_id", "record_key", name="uq_records_job_record_key"),
    )
    op.create_index("ix_records_job_last_seen", "extracted_records", ["job_id", "last_seen_at"])
    op.create_index("ix_records_content_hash", "extracted_records", ["content_hash"])
    op.create_index("ix_records_source_url", "extracted_records", ["source_url"])
    op.create_table(
        "run_record_observations",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("run_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("record_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("source_url", sa.Text(), nullable=False),
        sa.Column(
            "observed_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column("content_hash", sa.String(64), nullable=False),
        sa.Column("observed_data", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("extraction_evidence", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("schema_version", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(["record_id"], ["extracted_records.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["run_id"], ["scraping_runs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("run_id", "record_id", name="uq_observation_run_record"),
    )
    op.create_index(
        "ix_observations_record_observed", "run_record_observations", ["record_id", "observed_at"]
    )


def downgrade() -> None:
    op.drop_index("ix_observations_record_observed", table_name="run_record_observations")
    op.drop_table("run_record_observations")
    op.drop_index("ix_records_source_url", table_name="extracted_records")
    op.drop_index("ix_records_content_hash", table_name="extracted_records")
    op.drop_index("ix_records_job_last_seen", table_name="extracted_records")
    op.drop_table("extracted_records")
    op.execute("DROP TRIGGER scraping_runs_validate_transition ON scraping_runs")
    op.execute("DROP FUNCTION crawlmind_validate_run_transition")
    op.drop_index("uq_active_run_per_job", table_name="scraping_runs")
    op.drop_index("ix_scraping_runs_correlation_id", table_name="scraping_runs")
    op.drop_index("ix_runs_status_created", table_name="scraping_runs")
    op.drop_index("ix_runs_job_created", table_name="scraping_runs")
    op.drop_table("scraping_runs")
    op.execute("DROP TRIGGER scraping_job_versions_immutable ON scraping_job_versions")
    op.execute("DROP FUNCTION crawlmind_prevent_job_version_mutation")
    op.drop_index("ix_job_versions_job_created", table_name="scraping_job_versions")
    op.drop_table("scraping_job_versions")
    op.drop_index("ix_scraping_jobs_archived_at", table_name="scraping_jobs")
    op.drop_index("ix_scraping_jobs_name", table_name="scraping_jobs")
    op.drop_table("scraping_jobs")
