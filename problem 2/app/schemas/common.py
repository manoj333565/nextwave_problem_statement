"""Shared enums and evidence provenance models."""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum

from pydantic import BaseModel, Field


class HardwareDomain(StrEnum):
    """Supported hardware inspection domains."""

    CPU = "cpu"
    MEMORY = "memory"
    STORAGE = "storage"
    GPU = "gpu"
    MOTHERBOARD = "motherboard"
    SYSTEM = "system"


class AvailabilityStatus(StrEnum):
    """Whether a hardware field or domain was successfully obtained."""

    AVAILABLE = "available"
    PARTIAL = "partial"
    UNAVAILABLE = "unavailable"
    PERMISSION_DENIED = "permission_denied"
    TOOL_MISSING = "tool_missing"


class PermissionStatus(StrEnum):
    """Privilege outcome when collecting a piece of hardware data."""

    GRANTED = "granted"
    DENIED = "denied"
    NOT_APPLICABLE = "not_applicable"


class ConfidenceLevel(StrEnum):
    """Verification level of a collected hardware fact."""

    CONFIRMED = "confirmed"
    INFERRED = "inferred"
    UNVERIFIED = "unverified"


class EvidenceRecord(BaseModel):
    """Provenance record grounding a single hardware fact or domain observation."""

    field_name: str
    value_summary: str | None = None
    source: str
    collected_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    availability: AvailabilityStatus
    permission: PermissionStatus = PermissionStatus.GRANTED
    confidence: ConfidenceLevel = ConfidenceLevel.CONFIRMED
    notes: str | None = None


class CommandResponse(BaseModel):
    """Normalized outcome of executing an allow-listed inspection command."""

    tool_id: str
    stdout: str = ""
    stderr: str = ""
    exit_code: int = 0
    available: bool = True
    permission_denied: bool = False
    timed_out: bool = False
    truncated: bool = False
