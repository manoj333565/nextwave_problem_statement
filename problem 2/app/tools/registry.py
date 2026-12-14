"""Central controlled ToolRegistry gating all hardware inspection execution."""

from __future__ import annotations

import time
from datetime import UTC, datetime
from typing import Any, Protocol

from pydantic import BaseModel

from app.core.errors import SecurityViolationError
from app.inspectors import (
    CommandExecutor,
    CommandResponse,
    CPUInspector,
    GPUInspector,
    MemoryInspector,
    MotherboardInspector,
    StorageInspector,
    SystemEnvironment,
    SystemInspector,
)
from app.schemas.agent import HardwareSnapshot, ToolExecutionRecord
from app.schemas.common import HardwareDomain
from app.security.policy import ALLOWED_COMMANDS, AllowedCommandSpec
from app.security.runner import SafeCommandRunner
from app.security.validator import validate_domain_tool_arguments, validate_tool_id
from app.tools.definitions import DOMAIN_TOOLS, DomainToolSpec


class _DomainInspector(Protocol):
    def inspect(self) -> BaseModel: ...


class ToolRegistry:
    """Single controlled gateway for allow-listed hardware tools and commands."""

    def __init__(
        self,
        *,
        executor: CommandExecutor | None = None,
        env: SystemEnvironment | None = None,
    ) -> None:
        self._executor: CommandExecutor = executor or SafeCommandRunner()
        self._env: SystemEnvironment = env or SystemEnvironment()
        self._inspectors: dict[HardwareDomain, _DomainInspector] = {
            HardwareDomain.CPU: CPUInspector(executor=self, env=self._env),
            HardwareDomain.MEMORY: MemoryInspector(executor=self, env=self._env),
            HardwareDomain.STORAGE: StorageInspector(executor=self, env=self._env),
            HardwareDomain.GPU: GPUInspector(executor=self, env=self._env),
            HardwareDomain.MOTHERBOARD: MotherboardInspector(executor=self, env=self._env),
            HardwareDomain.SYSTEM: SystemInspector(executor=self, env=self._env),
        }

    def execute(self, tool_id: str) -> CommandResponse:
        """CommandExecutor interface: validate low-level `tool_id` before delegating."""
        validate_tool_id(tool_id)
        return self._executor.execute(tool_id)

    @staticmethod
    def list_domain_tools() -> list[DomainToolSpec]:
        """Return all registered high-level read-only inspection tools."""
        return list(DOMAIN_TOOLS.values())

    @staticmethod
    def list_allowed_commands() -> list[AllowedCommandSpec]:
        """Return all registered low-level OS command specs."""
        return list(ALLOWED_COMMANDS.values())

    def execute_domain_tool(
        self,
        tool_name: str,
        arguments: dict[str, Any] | None = None,
        *,
        snapshot: HardwareSnapshot | None = None,
        cache_ttl_by_domain: dict[HardwareDomain, int] | None = None,
    ) -> tuple[HardwareSnapshot, list[ToolExecutionRecord]]:
        """Validate and run an allow-listed domain inspection tool."""
        spec = DOMAIN_TOOLS.get(tool_name)
        if spec is None:
            raise SecurityViolationError(
                "Requested tool is not registered in ToolRegistry",
                details={"tool_name": tool_name},
            )

        validated_args = validate_domain_tool_arguments(tool_name, arguments)
        force_refresh = validated_args["refresh"]

        working = snapshot.model_copy(deep=True) if snapshot is not None else HardwareSnapshot()
        records: list[ToolExecutionRecord] = []
        now = datetime.now(UTC)

        for domain in spec.domains:
            existing = working.get_domain(domain)
            ttl = (cache_ttl_by_domain or {}).get(domain, 0)
            if (
                not force_refresh
                and existing is not None
                and hasattr(existing, "collected_at")
                and ttl > 0
            ):
                age_sec = (now - existing.collected_at).total_seconds()
                if age_sec <= ttl:
                    records.append(
                        ToolExecutionRecord(
                            tool_name=tool_name,
                            domains=[domain],
                            cached=True,
                            succeeded=True,
                            duration_ms=0.0,
                        )
                    )
                    continue

            started = time.perf_counter()
            inspector = self._inspectors[domain]
            domain_result = inspector.inspect()
            setattr(working, domain.value, domain_result)
            duration_ms = round((time.perf_counter() - started) * 1000.0, 2)
            records.append(
                ToolExecutionRecord(
                    tool_name=tool_name,
                    domains=[domain],
                    cached=False,
                    succeeded=True,
                    duration_ms=duration_ms,
                )
            )

        return working, records
