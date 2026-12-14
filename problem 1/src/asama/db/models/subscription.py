"""Subscription ORM model for agent-to-agent and topic-based subscriptions."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, String, Uuid, text
from sqlalchemy.orm import Mapped, mapped_column

from asama.db.models.company import utcnow
from asama.db.session import Base


class Subscription(Base):
    """Represents an agent-to-agent or topic-based subscription."""

    __tablename__ = "subscriptions"
    __table_args__ = (
        CheckConstraint("subscription_type IN ('agent', 'topic')", name="ck_sub_type"),
        CheckConstraint("delivery_mode IN ('always_notify', 'boosted')", name="ck_sub_delivery_mode"),
        CheckConstraint("status IN ('active', 'paused')", name="ck_sub_status"),
        CheckConstraint(
            "(subscription_type = 'agent' AND target_agent_id IS NOT NULL "
            "AND topic IS NULL AND target_agent_id <> subscriber_agent_id) OR "
            "(subscription_type = 'topic' AND topic IS NOT NULL AND target_agent_id IS NULL)",
            name="ck_sub_target_xor",
        ),
        CheckConstraint(
            "subscription_type = 'agent' OR delivery_mode = 'boosted'",
            name="ck_sub_always_notify_agent_only",
        ),
        Index(
            "uq_sub_agent",
            "subscriber_agent_id",
            "target_agent_id",
            unique=True,
            postgresql_where=text("subscription_type = 'agent'"),
            sqlite_where=text("subscription_type = 'agent'"),
        ),
        Index(
            "uq_sub_topic",
            "subscriber_agent_id",
            "topic",
            unique=True,
            postgresql_where=text("subscription_type = 'topic'"),
            sqlite_where=text("subscription_type = 'topic'"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    subscriber_agent_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("agents.id", ondelete="CASCADE"), nullable=False
    )
    subscription_type: Mapped[str] = mapped_column(String(16), nullable=False)
    target_agent_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("agents.id", ondelete="CASCADE"), nullable=True
    )
    topic: Mapped[str | None] = mapped_column(String(100), nullable=True)
    delivery_mode: Mapped[str] = mapped_column(String(24), nullable=False, default="boosted")
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="active")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )
