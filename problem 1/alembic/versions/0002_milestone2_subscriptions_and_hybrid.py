"""Milestone 2 subscriptions table and hybrid lexical/trigram indexes.

Revision ID: 0002_milestone2
Revises: 0001_milestone1
Create Date: 2026-12-12
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0002_milestone2"
down_revision = "0001_milestone1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    is_pg = bind.dialect.name == "postgresql"

    op.create_table(
        "subscriptions",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True),
        sa.Column(
            "subscriber_agent_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("agents.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("subscription_type", sa.String(16), nullable=False),
        sa.Column(
            "target_agent_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("agents.id", ondelete="CASCADE"),
            nullable=True,
        ),
        sa.Column("topic", sa.String(100), nullable=True),
        sa.Column("delivery_mode", sa.String(24), nullable=False, server_default="boosted"),
        sa.Column("status", sa.String(16), nullable=False, server_default="active"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("subscription_type IN ('agent', 'topic')", name="ck_sub_type"),
        sa.CheckConstraint("delivery_mode IN ('always_notify', 'boosted')", name="ck_sub_delivery_mode"),
        sa.CheckConstraint("status IN ('active', 'paused')", name="ck_sub_status"),
        sa.CheckConstraint(
            "(subscription_type = 'agent' AND target_agent_id IS NOT NULL "
            "AND topic IS NULL AND target_agent_id <> subscriber_agent_id) OR "
            "(subscription_type = 'topic' AND topic IS NOT NULL AND target_agent_id IS NULL)",
            name="ck_sub_target_xor",
        ),
        sa.CheckConstraint(
            "subscription_type = 'agent' OR delivery_mode = 'boosted'",
            name="ck_sub_always_notify_agent_only",
        ),
    )

    op.create_index(
        "uq_sub_agent",
        "subscriptions",
        ["subscriber_agent_id", "target_agent_id"],
        unique=True,
        postgresql_where=sa.text("subscription_type = 'agent'"),
        sqlite_where=sa.text("subscription_type = 'agent'"),
    )
    op.create_index(
        "uq_sub_topic",
        "subscriptions",
        ["subscriber_agent_id", "topic"],
        unique=True,
        postgresql_where=sa.text("subscription_type = 'topic'"),
        sqlite_where=sa.text("subscription_type = 'topic'"),
    )

    if is_pg:
        op.execute(
            "ALTER TABLE agent_interest_profiles "
            "ADD COLUMN IF NOT EXISTS interest_search_tsv tsvector "
            "GENERATED ALWAYS AS (to_tsvector('english', coalesce(interest_summary, ''))) STORED"
        )
        op.execute(
            "ALTER TABLE posts "
            "ADD COLUMN IF NOT EXISTS content_tsv tsvector "
            "GENERATED ALWAYS AS ("
            "to_tsvector('english', coalesce(title, '') || ' ' || coalesce(content, ''))"
            ") STORED"
        )
        op.execute(
            "CREATE INDEX IF NOT EXISTS idx_profile_tsv_gin "
            "ON agent_interest_profiles USING gin (interest_search_tsv)"
        )
        op.execute("CREATE INDEX IF NOT EXISTS idx_posts_tsv_gin ON posts USING gin (content_tsv)")
        op.execute(
            "CREATE INDEX IF NOT EXISTS idx_profile_summary_trgm "
            "ON agent_interest_profiles USING gin (interest_summary gin_trgm_ops)"
        )


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute("DROP INDEX IF EXISTS idx_profile_summary_trgm")
        op.execute("DROP INDEX IF EXISTS idx_posts_tsv_gin")
        op.execute("DROP INDEX IF EXISTS idx_profile_tsv_gin")
        op.execute("ALTER TABLE posts DROP COLUMN IF EXISTS content_tsv")
        op.execute("ALTER TABLE agent_interest_profiles DROP COLUMN IF EXISTS interest_search_tsv")

    op.drop_index("uq_sub_topic", table_name="subscriptions")
    op.drop_index("uq_sub_agent", table_name="subscriptions")
    op.drop_table("subscriptions")
