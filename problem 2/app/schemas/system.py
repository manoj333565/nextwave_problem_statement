"""Pydantic schema for Linux OS and platform details."""

from __future__ import annotations

from datetime import UTC, datetime

from pydantic import BaseModel, Field

from app.schemas.common import EvidenceRecord


class SystemInfo(BaseModel):
    """Normalized operating system and host platform metadata."""

    distro_name: str | None = None
    distro_version: str | None = None
    distro_pretty_name: str | None = None
    kernel_release: str | None = None
    kernel_version: str | None = None
    architecture: str | None = None
    hostname: str | None = None
    uptime_seconds: float | None = Field(default=None, ge=0.0)
    collected_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    evidence: list[EvidenceRecord] = Field(default_factory=list)
