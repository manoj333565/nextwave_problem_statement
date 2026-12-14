"""Pydantic schema for CPU inspection results."""

from __future__ import annotations

from datetime import UTC, datetime

from pydantic import BaseModel, Field

from app.schemas.common import EvidenceRecord


class CPUInfo(BaseModel):
    """Normalized CPU hardware specifications."""

    manufacturer: str | None = None
    model: str | None = None
    architecture: str | None = None
    physical_cores: int | None = Field(default=None, ge=1)
    logical_cores: int | None = Field(default=None, ge=1)
    min_freq_mhz: float | None = Field(default=None, ge=0.0)
    current_freq_mhz: float | None = Field(default=None, ge=0.0)
    max_freq_mhz: float | None = Field(default=None, ge=0.0)
    virtualization_supported: bool | None = None
    virtualization_type: str | None = None
    collected_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    evidence: list[EvidenceRecord] = Field(default_factory=list)
