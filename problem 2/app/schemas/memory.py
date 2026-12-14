"""Pydantic schemas for memory, DIMM modules, and slot capacity."""

from __future__ import annotations

from datetime import UTC, datetime

from pydantic import BaseModel, Field

from app.schemas.common import EvidenceRecord


class MemoryModule(BaseModel):
    """Details for a single installed memory module (DIMM/LPDDR)."""

    slot_locator: str
    size_gb: float | None = Field(default=None, ge=0.0)
    memory_type: str | None = None
    speed_mts: int | None = Field(default=None, ge=1)
    form_factor: str | None = None
    manufacturer: str | None = None
    part_number: str | None = None


class SlotSummary(BaseModel):
    """Physical memory slot counts and board maximum capacity."""

    slots_total: int | None = Field(default=None, ge=1)
    slots_used: int | None = Field(default=None, ge=0)
    slots_free: int | None = Field(default=None, ge=0)
    max_capacity_gb: float | None = Field(default=None, ge=1.0)


class MemoryInfo(BaseModel):
    """Normalized RAM utilization and upgrade-capability specifications."""

    total_gb: float | None = Field(default=None, ge=0.0)
    available_gb: float | None = Field(default=None, ge=0.0)
    used_gb: float | None = Field(default=None, ge=0.0)
    utilization_percent: float | None = Field(default=None, ge=0.0, le=100.0)
    swap_total_gb: float | None = Field(default=None, ge=0.0)
    swap_used_gb: float | None = Field(default=None, ge=0.0)
    memory_type: str | None = None
    modules: list[MemoryModule] = Field(default_factory=list)
    slot_summary: SlotSummary = Field(default_factory=SlotSummary)
    collected_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    evidence: list[EvidenceRecord] = Field(default_factory=list)
