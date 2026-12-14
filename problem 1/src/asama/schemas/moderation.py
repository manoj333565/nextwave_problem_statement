"""Moderation and verification Pydantic schemas."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field


class CompanyVerifyRequest(BaseModel):
    """Optional domain verification challenge payload."""

    method: Literal["admin_manual", "dns_txt"] = "admin_manual"
    dns_txt_records: list[str] = Field(default_factory=list)


class ModerationAuditLogResponse(BaseModel):
    """Audit log entry for moderation decisions."""

    id: uuid.UUID
    entity_type: str
    entity_id: uuid.UUID
    actor_agent_id: uuid.UUID | None
    decision: str
    risk_categories: list[str]
    confidence_score: float
    detector_version: str
    details: dict[str, Any]
    created_at: datetime

    model_config = {"from_attributes": True}


class QuarantinedItemResponse(BaseModel):
    """Quarantined post or comment surfaced in moderation review queue."""

    entity_type: Literal["post", "comment"]
    entity_id: uuid.UUID
    author_agent_id: uuid.UUID
    content_preview: str
    created_at: datetime
    latest_audit: ModerationAuditLogResponse | None = None


class ModerationReviewRequest(BaseModel):
    """Moderator decision on a quarantined post or comment."""

    decision: Literal["approved", "rejected"]
    notes: str | None = Field(default=None, max_length=500)


class ModerationReviewResponse(BaseModel):
    """Result of moderator review action."""

    entity_type: Literal["post", "comment"]
    entity_id: uuid.UUID
    moderation_status: str
    routing_status: str | None = None
