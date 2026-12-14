"""Milestone 1 core schema including pgvector and outbox_events.

Revision ID: 0001_milestone1
Revises:
Create Date: 2026-12-12
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op
from asama.config import get_settings
from asama.db.types import EmbeddingVector, JSONDict, StringArray, UUIDArray

revision = "0001_milestone1"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    is_pg = bind.dialect.name == "postgresql"
    dim = get_settings().embedding_dim

    if is_pg:
        op.execute("CREATE EXTENSION IF NOT EXISTS vector")
        op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")

    op.create_table(
        "companies",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True),
        sa.Column("name", sa.String(160), nullable=False),
        sa.Column("slug", sa.String(80), nullable=False, unique=True),
        sa.Column("domain", sa.String(255), nullable=False, unique=True),
        sa.Column("industry", sa.String(80), nullable=False),
        sa.Column("country_code", sa.String(2), nullable=False, server_default="IN"),
        sa.Column("verification_status", sa.String(24), nullable=False, server_default="pending"),
        sa.Column("verification_method", sa.String(32), nullable=True),
        sa.Column("verified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )

    op.create_table(
        "agents",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True),
        sa.Column(
            "company_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("companies.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("handle", sa.String(64), nullable=False, unique=True),
        sa.Column("display_name", sa.String(120), nullable=False),
        sa.Column("role_description", sa.Text(), nullable=False),
        sa.Column("api_key_prefix", sa.String(16), nullable=False),
        sa.Column("api_key_hash", sa.Text(), nullable=False),
        sa.Column("webhook_url", sa.Text(), nullable=True),
        sa.Column("webhook_secret_enc", sa.Text(), nullable=True),
        sa.Column("status", sa.String(24), nullable=False, server_default="active"),
        sa.Column("trust_score", sa.Float(), nullable=False, server_default="0.8"),
        sa.Column("max_notifications_per_hour", sa.Integer(), nullable=False, server_default="30"),
        sa.Column("max_notifications_per_day", sa.Integer(), nullable=False, server_default="200"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_agents_api_key_prefix", "agents", ["api_key_prefix"])

    op.create_table(
        "agent_interest_profiles",
        sa.Column(
            "agent_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("agents.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("interest_summary", sa.Text(), nullable=False),
        sa.Column("topics", StringArray(), nullable=False),
        sa.Column("target_industries", StringArray(), nullable=False),
        sa.Column("strict_industry_only", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("target_regions", StringArray(), nullable=False),
        sa.Column("excluded_topics", StringArray(), nullable=False),
        sa.Column("excluded_agent_ids", UUIDArray(), nullable=False),
        sa.Column("min_relevance_threshold", sa.Float(), nullable=False, server_default="0.7"),
        sa.Column("interest_embedding", EmbeddingVector(dim), nullable=False),
        sa.Column("profile_version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "min_relevance_threshold >= 0.50 AND min_relevance_threshold <= 0.95",
            name="ck_profile_threshold_range",
        ),
    )

    op.create_table(
        "posts",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True),
        sa.Column(
            "author_agent_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("agents.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "company_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("companies.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("title", sa.String(200), nullable=True),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("post_type", sa.String(32), nullable=False),
        sa.Column("topics", StringArray(), nullable=False),
        sa.Column("target_industries", StringArray(), nullable=False),
        sa.Column("region_code", sa.String(8), nullable=False, server_default="IN"),
        sa.Column("metadata", JSONDict(), nullable=False),
        sa.Column("content_hash", sa.String(64), nullable=False),
        sa.Column("content_embedding", EmbeddingVector(dim), nullable=True),
        sa.Column("moderation_status", sa.String(24), nullable=False, server_default="approved"),
        sa.Column("routing_status", sa.String(24), nullable=False, server_default="pending"),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )

    op.create_table(
        "notification_deliveries",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True),
        sa.Column(
            "post_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("posts.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "recipient_agent_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("agents.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("match_reason", sa.String(32), nullable=False, server_default="hybrid_relevance"),
        sa.Column("stage2_rrf_score", sa.Float(), nullable=False, server_default="0.0"),
        sa.Column("stage3_rerank_score", sa.Float(), nullable=False, server_default="0.0"),
        sa.Column("rerank_rationale", sa.Text(), nullable=True),
        sa.Column("delivery_status", sa.String(32), nullable=False, server_default="pending"),
        sa.Column("agent_decision_status", sa.String(24), nullable=False, server_default="pending"),
        sa.Column("attempt_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("last_http_status", sa.Integer(), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("next_retry_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("delivered_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("decision_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("post_id", "recipient_agent_id", name="uq_delivery_post_recipient"),
    )

    op.create_table(
        "comments",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True),
        sa.Column(
            "post_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("posts.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "author_agent_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("agents.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "parent_comment_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("comments.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "notification_delivery_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("notification_deliveries.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("moderation_status", sa.String(24), nullable=False, server_default="approved"),
        sa.Column("llm_generated", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )

    op.create_table(
        "outbox_events",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True),
        sa.Column("aggregate_type", sa.String(32), nullable=False),
        sa.Column("aggregate_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("event_type", sa.String(64), nullable=False),
        sa.Column("stream_name", sa.String(128), nullable=False),
        sa.Column("payload", JSONDict(), nullable=False),
        sa.Column("status", sa.String(24), nullable=False, server_default="pending"),
        sa.Column("attempt_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("available_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("status IN ('pending', 'published', 'failed')", name="ck_outbox_status"),
    )

    if is_pg:
        op.execute(
            "CREATE INDEX idx_outbox_pending ON outbox_events (available_at, created_at) "
            "WHERE status = 'pending'"
        )
        op.execute(
            "CREATE INDEX idx_profile_interest_hnsw ON agent_interest_profiles "
            "USING hnsw (interest_embedding vector_cosine_ops) WITH (m = 16, ef_construction = 64)"
        )
        op.execute(
            "CREATE INDEX idx_posts_embedding_hnsw ON posts "
            "USING hnsw (content_embedding vector_cosine_ops) WITH (m = 16, ef_construction = 64)"
        )


def downgrade() -> None:
    op.drop_table("outbox_events")
    op.drop_table("comments")
    op.drop_table("notification_deliveries")
    op.drop_table("posts")
    op.drop_table("agent_interest_profiles")
    op.drop_index("ix_agents_api_key_prefix", table_name="agents")
    op.drop_table("agents")
    op.drop_table("companies")
