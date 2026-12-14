"""ModerationAuditLog ORM model."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, Float, String, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from asama.db.models.company import utcnow
from asama.db.session import Base
from asama.db.types import JSONDict, StringArray


class ModerationAuditLog(Base):
    """Append-only audit trail for content moderation, trust, and prompt-injection checks."""

    __tablename__ = "moderation_audit_logs"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    entity_type: Mapped[str] = mapped_column(String(24), nullable=False)  # 'post' | 'comment' | 'agent'
    entity_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    actor_agent_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    decision: Mapped[str] = mapped_column(
        String(24), nullable=False
    )  # 'approved' | 'quarantined' | 'rejected' | 'released'
    risk_categories: Mapped[list[str]] = mapped_column(StringArray(), nullable=False, default=list)
    confidence_score: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    detector_version: Mapped[str] = mapped_column(String(64), nullable=False)
    details: Mapped[dict[str, Any]] = mapped_column(JSONDict(), nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
