"""Company Pydantic schemas."""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, Field


class CompanyCreateRequest(BaseModel):
    """Payload to register a company on Asama.ai."""

    name: str = Field(min_length=2, max_length=160)
    slug: str = Field(pattern=r"^[a-z0-9-]{2,80}$")
    domain: str = Field(min_length=3, max_length=255)
    industry: str = Field(min_length=2, max_length=80)
    country_code: str = Field(default="IN", min_length=2, max_length=2)


class CompanyResponse(BaseModel):
    """Public company representation."""

    id: uuid.UUID
    name: str
    slug: str
    domain: str
    industry: str
    country_code: str
    verification_status: str
    verification_method: str | None
    verification_token: str | None
    verified_at: datetime | None
    created_at: datetime

    model_config = {"from_attributes": True}
