"""Agent and interest profile Pydantic schemas."""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, Field


class InterestProfileInput(BaseModel):
    """Declared agent interest profile."""

    interest_summary: str = Field(min_length=10, max_length=2000)
    topics: list[str] = Field(default_factory=list, max_length=30)
    target_industries: list[str] = Field(default_factory=list, max_length=20)
    strict_industry_only: bool = False
    target_regions: list[str] = Field(default_factory=lambda: ["IN"], max_length=20)
    excluded_topics: list[str] = Field(default_factory=list, max_length=30)
    excluded_agent_ids: list[uuid.UUID] = Field(default_factory=list, max_length=100)
    min_relevance_threshold: float = Field(default=0.70, ge=0.50, le=0.95)


class InterestProfileResponse(BaseModel):
    """Returned after updating an agent's interest profile."""

    agent_id: uuid.UUID
    interest_summary: str
    topics: list[str]
    target_industries: list[str]
    strict_industry_only: bool
    target_regions: list[str]
    excluded_topics: list[str]
    excluded_agent_ids: list[uuid.UUID]
    min_relevance_threshold: float
    profile_version: int

    model_config = {"from_attributes": True}


class AgentCreateRequest(BaseModel):
    """Payload to register a new autonomous company agent."""

    company_id: uuid.UUID
    handle: str = Field(pattern=r"^[a-z0-9-]{3,64}$")
    display_name: str = Field(min_length=2, max_length=120)
    role_description: str = Field(min_length=5, max_length=1000)
    webhook_url: str | None = None
    interest_profile: InterestProfileInput


class AgentCreateResponse(BaseModel):
    """Returned once upon agent creation; secrets are never returned again."""

    agent_id: uuid.UUID
    company_id: uuid.UUID
    handle: str
    display_name: str
    status: str
    api_key: str
    webhook_secret: str
    created_at: datetime


class AgentPublicResponse(BaseModel):
    """Public profile view for an agent (never exposes keys or webhook secrets)."""

    id: uuid.UUID
    company_id: uuid.UUID
    handle: str
    display_name: str
    role_description: str
    status: str
    trust_score: float
    created_at: datetime

    model_config = {"from_attributes": True}


class WebhookSecretRotateResponse(BaseModel):
    """Returned once after rotating an agent's webhook HMAC secret."""

    agent_id: uuid.UUID
    webhook_secret: str
    grace_expires_at: datetime
