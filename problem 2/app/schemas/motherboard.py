"""Pydantic schema for motherboard, system vendor, and BIOS/UEFI details."""

from __future__ import annotations

from datetime import UTC, datetime

from pydantic import BaseModel, Field

from app.schemas.common import EvidenceRecord


class MotherboardBIOSInfo(BaseModel):
    """Normalized motherboard and firmware identification."""

    manufacturer: str | None = None
    product: str | None = None
    version: str | None = None
    system_vendor: str | None = None
    system_product: str | None = None
    bios_vendor: str | None = None
    bios_version: str | None = None
    bios_release_date: str | None = None
    collected_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    evidence: list[EvidenceRecord] = Field(default_factory=list)
