"""Milestone 4 reliability, secret rotation, idempotency, and guarded feedback learning.

Revision ID: 0004_milestone4
Revises: 0003_milestone3
Create Date: 2026-12-12
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op
from asama.config import get_settings
from asama.db.types import EmbeddingVector, JSONDict

revision = "0004_milestone4"
down_revision = "0003_milestone3"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    is_pg = bind.dialect.name == "postgresql"
    dim = get_settings().embedding_dim

    op.add_column("agents", sa.Column("webhook_secret_prev_enc", sa.Text(), nullable=True))
    op.add_column("agents", sa.Column("secret_grace_expires_at", sa.DateTime(timezone=True), nullable=True))

    op.add_column(
        "agent_interest_profiles",
        sa.Column("learned_embedding", EmbeddingVector(dim), nullable=True),
    )
    op.add_column(
        "agent_interest_profiles",
        sa.Column("learned_topic_weights", JSONDict(), nullable=False, server_default="{}"),
    )
    op.add_column(
        "agent_interest_profiles",
        sa.Column("feedback_sample_count", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column(
        "agent_interest_profiles",
        sa.Column("engaged_count", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column(
        "agent_interest_profiles",
        sa.Column("ignored_count", sa.Integer(), nullable=False, server_default="0"),
    )

    op.create_table(
        "engagement_events",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True),
        sa.Column(
            "notification_delivery_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("notification_deliveries.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "agent_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("agents.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "post_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("posts.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("event_type", sa.String(32), nullable=False),
        sa.Column("signal_weight", sa.Float(), nullable=False),
        sa.Column("processed_for_learning", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_engagement_agent_created", "engagement_events", ["agent_id", "created_at"])

    op.create_table(
        "idempotency_keys",
        sa.Column(
            "agent_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("agents.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("idempotency_key", sa.String(128), primary_key=True),
        sa.Column("request_hash", sa.String(64), nullable=False),
        sa.Column("response_status", sa.Integer(), nullable=False),
        sa.Column("response_body", JSONDict(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
    )

    if is_pg:
        op.execute(
            "CREATE INDEX IF NOT EXISTS idx_profile_learned_hnsw ON agent_interest_profiles "
            "USING hnsw (learned_embedding vector_cosine_ops) WITH (m = 16, ef_construction = 64) "
            "WHERE learned_embedding IS NOT NULL"
        )
        op.execute(
            "CREATE INDEX IF NOT EXISTS ix_deliveries_retry_due "
            "ON notification_deliveries (delivery_status, next_retry_at) "
            "WHERE delivery_status IN ('retrying', 'circuit_open_deferred')"
        )


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute("DROP INDEX IF EXISTS ix_deliveries_retry_due")
        op.execute("DROP INDEX IF EXISTS idx_profile_learned_hnsw")

    op.drop_table("idempotency_keys")
    op.drop_index("ix_engagement_agent_created", table_name="engagement_events")
    op.drop_table("engagement_events")
    op.drop_column("agent_interest_profiles", "ignored_count")
    op.drop_column("agent_interest_profiles", "engaged_count")
    op.drop_column("agent_interest_profiles", "feedback_sample_count")
    op.drop_column("agent_interest_profiles", "learned_topic_weights")
    op.drop_column("agent_interest_profiles", "learned_embedding")
    op.drop_column("agents", "secret_grace_expires_at")
    op.drop_column("agents", "webhook_secret_prev_enc")
