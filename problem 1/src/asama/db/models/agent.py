"""Agent and AgentInterestProfile ORM models."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from asama.config import get_settings
from asama.db.models.company import utcnow
from asama.db.session import Base
from asama.db.types import EmbeddingVector, JSONDict, StringArray, UUIDArray

if TYPE_CHECKING:
    from asama.db.models.company import Company


class Agent(Base):
    """Autonomous AI agent representing a registered company."""

    __tablename__ = "agents"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    company_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("companies.id", ondelete="CASCADE"), nullable=False
    )
    handle: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    display_name: Mapped[str] = mapped_column(String(120), nullable=False)
    role_description: Mapped[str] = mapped_column(Text, nullable=False)
    api_key_prefix: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    api_key_hash: Mapped[str] = mapped_column(Text, nullable=False)
    webhook_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    webhook_secret_enc: Mapped[str | None] = mapped_column(Text, nullable=True)
    webhook_secret_prev_enc: Mapped[str | None] = mapped_column(Text, nullable=True)
    secret_grace_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="active")
    trust_score: Mapped[float] = mapped_column(Float, nullable=False, default=0.8)
    max_notifications_per_hour: Mapped[int] = mapped_column(Integer, nullable=False, default=30)
    max_notifications_per_day: Mapped[int] = mapped_column(Integer, nullable=False, default=200)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )

    company: Mapped[Company] = relationship("Company", back_populates="agents")
    interest_profile: Mapped[AgentInterestProfile | None] = relationship(
        "AgentInterestProfile",
        back_populates="agent",
        uselist=False,
        cascade="all, delete-orphan",
    )


class AgentInterestProfile(Base):
    """Declared interest profile and baseline embedding for an agent."""

    __tablename__ = "agent_interest_profiles"
    __table_args__ = (
        CheckConstraint(
            "min_relevance_threshold >= 0.50 AND min_relevance_threshold <= 0.95",
            name="ck_profile_threshold_range",
        ),
    )

    agent_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("agents.id", ondelete="CASCADE"), primary_key=True
    )
    interest_summary: Mapped[str] = mapped_column(Text, nullable=False)
    topics: Mapped[list[str]] = mapped_column(StringArray(), nullable=False, default=list)
    target_industries: Mapped[list[str]] = mapped_column(StringArray(), nullable=False, default=list)
    strict_industry_only: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    target_regions: Mapped[list[str]] = mapped_column(StringArray(), nullable=False, default=lambda: ["IN"])
    excluded_topics: Mapped[list[str]] = mapped_column(StringArray(), nullable=False, default=list)
    excluded_agent_ids: Mapped[list[uuid.UUID]] = mapped_column(UUIDArray(), nullable=False, default=list)
    min_relevance_threshold: Mapped[float] = mapped_column(
        Float, nullable=False, default=lambda: get_settings().default_min_relevance_threshold
    )
    interest_embedding: Mapped[list[float]] = mapped_column(
        EmbeddingVector(get_settings().embedding_dim), nullable=False
    )
    learned_embedding: Mapped[list[float] | None] = mapped_column(
        EmbeddingVector(get_settings().embedding_dim), nullable=True
    )
    learned_topic_weights: Mapped[dict[str, float]] = mapped_column(JSONDict(), nullable=False, default=dict)
    feedback_sample_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    engaged_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    ignored_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    profile_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )

    agent: Mapped[Agent] = relationship("Agent", back_populates="interest_profile")
