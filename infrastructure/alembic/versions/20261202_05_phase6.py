"""Add accounts, hashed sessions, security audit, and explicit ownership."""

import sqlalchemy as sa
from alembic import op

revision = "20261202_05"
down_revision = "20261128_04"
branch_labels = None
depends_on = None


def upgrade() -> None:
    timestamp = sa.DateTime(timezone=True)
    op.create_table(
        "users",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("email", sa.String(320), nullable=False),
        sa.Column("normalized_email", sa.String(320), nullable=False, unique=True),
        sa.Column("display_name", sa.String(100), nullable=False),
        sa.Column("password_hash", sa.String(255), nullable=False),
        sa.Column("role", sa.String(12), nullable=False, server_default="user"),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("theme", sa.String(12), nullable=False, server_default="system"),
        sa.Column("timezone", sa.String(100), nullable=False, server_default="UTC"),
        sa.Column("created_at", timestamp, nullable=False),
        sa.Column("updated_at", timestamp, nullable=False),
        sa.Column("last_login_at", timestamp),
        sa.CheckConstraint("role IN ('user', 'admin')", name="ck_users_role"),
        sa.CheckConstraint("theme IN ('system', 'light', 'dark')", name="ck_users_theme"),
    )
    op.create_table(
        "user_sessions",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("token_hash", sa.String(64), nullable=False, unique=True),
        sa.Column("created_at", timestamp, nullable=False),
        sa.Column("last_seen_at", timestamp, nullable=False),
        sa.Column("expires_at", timestamp, nullable=False),
        sa.Column("revoked_at", timestamp),
    )
    op.create_index("ix_user_sessions_user_id", "user_sessions", ["user_id"])
    op.create_index("ix_user_sessions_expires_at", "user_sessions", ["expires_at"])
    op.create_table(
        "security_audit_logs",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("actor_user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("action", sa.String(80), nullable=False),
        sa.Column("resource_type", sa.String(60), nullable=False),
        sa.Column("resource_id", sa.Uuid()),
        sa.Column("outcome", sa.String(12), nullable=False),
        sa.Column("correlation_id", sa.String(100)),
        sa.Column("created_at", timestamp, nullable=False),
        sa.CheckConstraint("outcome IN ('success', 'denied')", name="ck_security_audit_outcome"),
    )
    op.create_index(
        "ix_security_audit_logs_actor_user_id", "security_audit_logs", ["actor_user_id"]
    )
    op.create_index("ix_security_audit_logs_created_at", "security_audit_logs", ["created_at"])
    op.create_table(
        "auth_request_buckets",
        sa.Column("key", sa.String(64), primary_key=True),
        sa.Column("expires_at", timestamp, nullable=False),
        sa.Column("requests", sa.Integer(), nullable=False),
        sa.CheckConstraint("requests > 0", name="ck_auth_bucket_positive"),
    )
    op.create_index("ix_auth_request_buckets_expires_at", "auth_request_buckets", ["expires_at"])
    # Initial assignment is one-way, including during concurrent API requests.
    op.execute("""
        CREATE FUNCTION crawlmind_preserve_owner() RETURNS trigger AS $$
        BEGIN
            IF OLD.owner_id IS NOT NULL AND NEW.owner_id IS DISTINCT FROM OLD.owner_id THEN
                RAISE EXCEPTION 'assigned resource owner is immutable' USING ERRCODE = '23514';
            END IF;
            RETURN NEW;
        END
        $$ LANGUAGE plpgsql
    """)
    for table in ("scraping_jobs", "ai_operations"):
        op.add_column(table, sa.Column("owner_id", sa.Uuid()))
        op.create_foreign_key(
            f"fk_{table}_owner", table, "users", ["owner_id"], ["id"], ondelete="RESTRICT"
        )
        op.create_index(f"ix_{table}_owner_id", table, ["owner_id"])
        op.execute(f"""
            CREATE TRIGGER preserve_owner BEFORE UPDATE OF owner_id ON {table}
            FOR EACH ROW EXECUTE FUNCTION crawlmind_preserve_owner()
        """)


def downgrade() -> None:
    for table in ("ai_operations", "scraping_jobs"):
        op.execute(f"DROP TRIGGER preserve_owner ON {table}")
        op.drop_index(f"ix_{table}_owner_id", table_name=table)
        op.drop_constraint(f"fk_{table}_owner", table, type_="foreignkey")
        op.drop_column(table, "owner_id")
    op.execute("DROP FUNCTION crawlmind_preserve_owner()")
    op.drop_table("auth_request_buckets")
    op.drop_table("security_audit_logs")
    op.drop_table("user_sessions")
    op.drop_table("users")
