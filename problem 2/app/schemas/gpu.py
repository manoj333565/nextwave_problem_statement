"""Pydantic schemas for GPU inspection results."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.schemas.common import EvidenceRecord

GPUClass = Literal["integrated", "dedicated", "unknown"]


class GPUDevice(BaseModel):
    """Normalized display/graphics controller details."""

    pci_slot: str | None = None
    manufacturer: str | None = None
    model: str | None = None
    gpu_class: GPUClass = "unknown"
    vram_mb: int | None = Field(default=None, ge=1)
    driver: str | None = None
    pci_id: str | None = None


class GPUInfo(BaseModel):
    """Normalized GPU inventory across integrated and discrete devices."""

    devices: list[GPUDevice] = Field(default_factory=list)
    collected_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    evidence: list[EvidenceRecord] = Field(default_factory=list)
