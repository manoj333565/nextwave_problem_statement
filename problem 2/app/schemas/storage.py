"""Pydantic schemas for storage devices and partitions."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.schemas.common import EvidenceRecord

DiskType = Literal["ssd", "hdd", "emmc", "unknown"]
TransportType = Literal["nvme", "sata", "usb", "mmc", "virtio", "unknown"]


class PartitionInfo(BaseModel):
    """Normalized partition and filesystem usage details."""

    name: str
    filesystem: str | None = None
    size_gb: float | None = Field(default=None, ge=0.0)
    available_gb: float | None = Field(default=None, ge=0.0)
    mountpoint: str | None = None


class StorageDevice(BaseModel):
    """Normalized physical disk / block device details."""

    name: str
    model: str | None = None
    size_gb: float | None = Field(default=None, ge=0.0)
    disk_type: DiskType = "unknown"
    transport: TransportType = "unknown"
    rotational: bool | None = None
    partitions: list[PartitionInfo] = Field(default_factory=list)


class StorageInfo(BaseModel):
    """Normalized storage overview across all detected block devices."""

    devices: list[StorageDevice] = Field(default_factory=list)
    total_capacity_gb: float | None = Field(default=None, ge=0.0)
    total_available_gb: float | None = Field(default=None, ge=0.0)
    collected_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    evidence: list[EvidenceRecord] = Field(default_factory=list)
