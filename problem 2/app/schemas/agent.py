"""Pydantic schemas for agent snapshots, tool calls, and grounded answers."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, Field

from app.schemas.common import EvidenceRecord, HardwareDomain
from app.schemas.cpu import CPUInfo
from app.schemas.gpu import GPUInfo
from app.schemas.memory import MemoryInfo
from app.schemas.motherboard import MotherboardBIOSInfo
from app.schemas.storage import StorageInfo
from app.schemas.system import SystemInfo


class HardwareSnapshot(BaseModel):
    """Aggregated per-domain hardware inspection snapshot for a conversation."""

    cpu: CPUInfo | None = None
    memory: MemoryInfo | None = None
    storage: StorageInfo | None = None
    gpu: GPUInfo | None = None
    motherboard: MotherboardBIOSInfo | None = None
    system: SystemInfo | None = None

    def get_domain(self, domain: HardwareDomain) -> BaseModel | None:
        """Return the cached domain model if present."""
        return getattr(self, domain.value, None)

    def all_evidence(self) -> list[EvidenceRecord]:
        """Collect all evidence records across populated hardware domains."""
        records: list[EvidenceRecord] = []
        for domain in HardwareDomain:
            model = self.get_domain(domain)
            if model is not None and hasattr(model, "evidence"):
                records.extend(model.evidence)
        return records


class ToolRequest(BaseModel):
    """Validated request to execute an allow-listed inspection tool."""

    tool_name: str
    arguments: dict[str, Any] = Field(default_factory=dict)


class ToolExecutionRecord(BaseModel):
    """Audit record of a tool invocation during an agent turn."""

    tool_name: str
    domains: list[HardwareDomain] = Field(default_factory=list)
    cached: bool = False
    succeeded: bool = True
    duration_ms: float = 0.0
    error: str | None = None
    executed_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class AnswerPayload(BaseModel):
    """Structured final response combining answer prose and grounded provenance."""

    answer_text: str
    domains_used: list[HardwareDomain] = Field(default_factory=list)
    confirmed_facts: list[str] = Field(default_factory=list)
    inferences: list[str] = Field(default_factory=list)
    unknown_items: list[str] = Field(default_factory=list)
    permission_warnings: list[str] = Field(default_factory=list)
    evidence: list[EvidenceRecord] = Field(default_factory=list)
    tool_executions: list[ToolExecutionRecord] = Field(default_factory=list)
