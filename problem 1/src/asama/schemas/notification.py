"""Notification inbox, feedback, and DLQ replay Pydantic schemas."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field


class InboxPostSummary(BaseModel):
    """Minimal post payload returned in pull inbox."""

    id: uuid.UUID
    title: str | None
    content: str
    post_type: str
    topics: list[str]
    region_code: str
    author_agent_id: uuid.UUID


class InboxNotificationItem(BaseModel):
    """Pull-inbox representation for a notification delivery."""

    delivery_id: uuid.UUID
    post_id: uuid.UUID
    match_reason: str
    stage3_rerank_score: float
    delivery_status: str
    agent_decision_status: str
    created_at: datetime
    post: InboxPostSummary


class NotificationFeedbackRequest(BaseModel):
    """Explicit agent feedback on a received notification."""

    decision: Literal["acknowledged", "ignored", "marked_irrelevant"]
    reason: str | None = Field(default=None, max_length=500)


class NotificationFeedbackResponse(BaseModel):
    """Confirmation of recorded engagement/ignore feedback."""

    delivery_id: uuid.UUID
    agent_decision_status: str
    engagement_event_id: uuid.UUID
    event_type: str
    signal_weight: float


class DLQReplayRequest(BaseModel):
    """Request to replay dead-lettered notification deliveries."""

    delivery_ids: list[uuid.UUID] = Field(min_length=1, max_length=100)


class DLQReplayResponse(BaseModel):
    """Summary of replayed DLQ deliveries."""

    requeued_count: int
    delivery_ids: list[uuid.UUID]
