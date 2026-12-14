"""Inspection orchestration service managing ToolRegistry calls and cache TTLs."""

from __future__ import annotations

from app.core.config import Settings
from app.schemas.agent import HardwareSnapshot, ToolExecutionRecord, ToolRequest
from app.schemas.common import HardwareDomain
from app.tools.registry import ToolRegistry

_DOMAIN_TO_TOOL: dict[HardwareDomain, str] = {
    HardwareDomain.CPU: "inspect_cpu",
    HardwareDomain.MEMORY: "inspect_memory",
    HardwareDomain.STORAGE: "inspect_storage",
    HardwareDomain.GPU: "inspect_gpu",
    HardwareDomain.MOTHERBOARD: "inspect_motherboard",
    HardwareDomain.SYSTEM: "inspect_system",
}


class InspectionService:
    """Coordinates domain inspections through the controlled ToolRegistry."""

    def __init__(
        self,
        registry: ToolRegistry,
        *,
        settings: Settings | None = None,
    ) -> None:
        self._registry = registry
        self._settings = settings or Settings()

    def cache_ttl_map(self) -> dict[HardwareDomain, int]:
        """Return per-domain cache TTLs balancing static specs and live metrics."""
        static_ttl = self._settings.static_cache_ttl_sec
        dynamic_ttl = self._settings.dynamic_cache_ttl_sec
        return {
            HardwareDomain.CPU: static_ttl,
            HardwareDomain.MEMORY: dynamic_ttl,
            HardwareDomain.STORAGE: static_ttl,
            HardwareDomain.GPU: static_ttl,
            HardwareDomain.MOTHERBOARD: static_ttl,
            HardwareDomain.SYSTEM: dynamic_ttl,
        }

    def execute_tool_request(
        self,
        request: ToolRequest,
        *,
        snapshot: HardwareSnapshot | None = None,
    ) -> tuple[HardwareSnapshot, list[ToolExecutionRecord]]:
        """Execute a validated `ToolRequest` through `ToolRegistry`."""
        return self._registry.execute_domain_tool(
            request.tool_name,
            request.arguments,
            snapshot=snapshot,
            cache_ttl_by_domain=self.cache_ttl_map(),
        )

    def inspect_domains(
        self,
        domains: list[HardwareDomain],
        *,
        snapshot: HardwareSnapshot | None = None,
        refresh: bool = False,
    ) -> tuple[HardwareSnapshot, list[ToolExecutionRecord]]:
        """Inspect one or more domains sequentially, reusing fresh cached snapshots."""
        current = snapshot or HardwareSnapshot()
        all_records: list[ToolExecutionRecord] = []
        seen: set[HardwareDomain] = set()

        for domain in domains:
            if domain in seen:
                continue
            seen.add(domain)
            tool_name = _DOMAIN_TO_TOOL[domain]
            current, records = self.execute_tool_request(
                ToolRequest(tool_name=tool_name, arguments={"refresh": refresh}),
                snapshot=current,
            )
            all_records.extend(records)

        return current, all_records
