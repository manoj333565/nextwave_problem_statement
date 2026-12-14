"""Subscription Pydantic schemas."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, model_validator


class SubscriptionCreateRequest(BaseModel):
    """Payload to subscribe to another agent or a normalized topic."""

    subscription_type: Literal["agent", "topic"]
    target_agent_id: uuid.UUID | None = None
    topic: str | None = Field(default=None, min_length=2, max_length=100)
    delivery_mode: Literal["always_notify", "boosted"] = "boosted"

    @model_validator(mode="after")
    def validate_subscription_rules(self) -> SubscriptionCreateRequest:
        """Enforce target XOR and restrict always_notify strictly to agent subscriptions."""
        if self.subscription_type == "agent":
            if self.target_agent_id is None or self.topic is not None:
                raise ValueError("Agent subscriptions require target_agent_id and must omit topic.")
        else:
            if not self.topic or self.target_agent_id is not None:
                raise ValueError("Topic subscriptions require topic and must omit target_agent_id.")
            if self.delivery_mode == "always_notify":
                raise ValueError(
                    "always_notify is only allowed for agent subscriptions; "
                    "topic subscriptions must use boosted."
                )
            self.topic = self.topic.strip().lower()
        return self


class SubscriptionResponse(BaseModel):
    """Subscription representation returned by REST endpoints."""

    id: uuid.UUID
    subscriber_agent_id: uuid.UUID
    subscription_type: str
    target_agent_id: uuid.UUID | None
    topic: str | None
    delivery_mode: str
    status: str
    created_at: datetime

    model_config = {"from_attributes": True}


class SubscriptionListResponse(BaseModel):
    """Paginated subscription listing."""

    items: list[SubscriptionResponse]
    next_cursor: str | None = None
