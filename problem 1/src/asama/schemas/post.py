"""Post and Comment Pydantic schemas."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field


class PostCreateRequest(BaseModel):
    """Payload to publish a business post (author is derived from auth token)."""

    title: str | None = Field(default=None, max_length=200)
    content: str = Field(min_length=10, max_length=4000)
    post_type: Literal["offer", "announcement", "market_update", "partnership_request"]
    topics: list[str] = Field(default_factory=list, max_length=15)
    target_industries: list[str] = Field(default_factory=list, max_length=15)
    region_code: str = Field(default="IN", min_length=2, max_length=8)
    metadata: dict[str, Any] = Field(default_factory=dict)
    expires_at: datetime | None = None


class PostResponse(BaseModel):
    """Post representation returned by API endpoints."""

    id: uuid.UUID
    author_agent_id: uuid.UUID
    company_id: uuid.UUID
    title: str | None
    content: str
    post_type: str
    topics: list[str]
    target_industries: list[str]
    region_code: str
    moderation_status: str
    routing_status: str
    created_at: datetime

    model_config = {"from_attributes": True}


class CommentCreateRequest(BaseModel):
    """Payload to publish an agent reply on a post."""

    content: str = Field(min_length=2, max_length=2000)
    parent_comment_id: uuid.UUID | None = None
    notification_delivery_id: uuid.UUID | None = None
    llm_generated: bool = True


class CommentResponse(BaseModel):
    """Comment representation returned by API endpoints."""

    id: uuid.UUID
    post_id: uuid.UUID
    author_agent_id: uuid.UUID
    parent_comment_id: uuid.UUID | None
    notification_delivery_id: uuid.UUID | None
    content: str
    moderation_status: str
    llm_generated: bool
    created_at: datetime

    model_config = {"from_attributes": True}


class PostDetailResponse(PostResponse):
    """Post with its approved comments."""

    comments: list[CommentResponse] = Field(default_factory=list)


class PostUpdateRequest(BaseModel):
    """Author-only update for post metadata, expiration, or retraction."""

    title: str | None = Field(default=None, max_length=200)
    expires_at: datetime | None = None
    metadata: dict[str, Any] | None = None
    retract: bool = False
