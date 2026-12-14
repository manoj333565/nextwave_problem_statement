"""Milestone 3 moderation audit logs and company verification token.

Revision ID: 0003_milestone3
Revises: 0002_milestone2
Create Date: 2026-12-12
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op
from asama.db.types import JSONDict, StringArray

revision = "0003_milestone3"
down_revision = "0002_milestone2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("companies", sa.Column("verification_token", sa.String(128), nullable=True))

    op.create_table(
        "moderation_audit_logs",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True),
        sa.Column("entity_type", sa.String(24), nullable=False),
        sa.Column("entity_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("actor_agent_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("decision", sa.String(24), nullable=False),
        sa.Column("risk_categories", StringArray(), nullable=False),
        sa.Column("confidence_score", sa.Float(), nullable=False, server_default="0.0"),
        sa.Column("detector_version", sa.String(64), nullable=False),
        sa.Column("details", JSONDict(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        "ix_mod_audit_entity",
        "moderation_audit_logs",
        ["entity_type", "entity_id", "created_at"],
    )
    op.create_index(
        "ix_posts_author_hash_created",
        "posts",
        ["author_agent_id", "content_hash", "created_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_posts_author_hash_created", table_name="posts")
    op.drop_index("ix_mod_audit_entity", table_name="moderation_audit_logs")
    op.drop_table("moderation_audit_logs")
    op.drop_column("companies", "verification_token")
