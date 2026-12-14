"""Normalized Pydantic hardware and agent schemas."""

from app.schemas.agent import AnswerPayload, HardwareSnapshot, ToolExecutionRecord, ToolRequest
from app.schemas.common import (
    AvailabilityStatus,
    CommandResponse,
    ConfidenceLevel,
    EvidenceRecord,
    HardwareDomain,
    PermissionStatus,
)
from app.schemas.cpu import CPUInfo
from app.schemas.gpu import GPUClass, GPUDevice, GPUInfo
from app.schemas.memory import MemoryInfo, MemoryModule, SlotSummary
from app.schemas.motherboard import MotherboardBIOSInfo
from app.schemas.storage import DiskType, PartitionInfo, StorageDevice, StorageInfo, TransportType
from app.schemas.system import SystemInfo

__all__ = [
    "AnswerPayload",
    "AvailabilityStatus",
    "CPUInfo",
    "CommandResponse",
    "ConfidenceLevel",
    "DiskType",
    "EvidenceRecord",
    "GPUClass",
    "GPUDevice",
    "GPUInfo",
    "HardwareDomain",
    "HardwareSnapshot",
    "MemoryInfo",
    "MemoryModule",
    "MotherboardBIOSInfo",
    "PartitionInfo",
    "PermissionStatus",
    "SlotSummary",
    "StorageDevice",
    "StorageInfo",
    "SystemInfo",
    "ToolExecutionRecord",
    "ToolRequest",
    "TransportType",
]
