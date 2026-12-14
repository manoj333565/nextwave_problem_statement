"""Base abstractions and dependency-injection interfaces for hardware inspectors."""

from __future__ import annotations

import platform
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol

import psutil

from app.core.errors import SecurityViolationError
from app.schemas.common import (
    AvailabilityStatus,
    ConfidenceLevel,
    EvidenceRecord,
    PermissionStatus,
)
from app.schemas.common import (
    CommandResponse as CommandResponse,
)
from app.security.validator import validate_sysfs_relative_path


class CommandExecutor(Protocol):
    """Protocol implemented by the ToolRegistry/command runner for inspectors."""

    def execute(self, tool_id: str) -> CommandResponse:
        """Execute a registered allow-listed command by its fixed tool_id."""


class NullCommandExecutor:
    """Fallback command executor reporting all external commands unavailable."""

    def execute(self, tool_id: str) -> CommandResponse:
        return CommandResponse(
            tool_id=tool_id,
            exit_code=127,
            available=False,
            stderr=f"No command executor configured for {tool_id}",
        )


@dataclass(frozen=True)
class VirtualMemorySnapshot:
    total: int
    available: int
    used: int
    percent: float


@dataclass(frozen=True)
class SwapSnapshot:
    total: int
    used: int


@dataclass(frozen=True)
class CpuFreqSnapshot:
    current: float | None
    min: float | None
    max: float | None


class PsutilAdapter(Protocol):
    """Injectable wrapper over psutil so tests remain independent of host hardware."""

    def cpu_count_logical(self) -> int | None: ...
    def cpu_count_physical(self) -> int | None: ...
    def cpu_freq(self) -> CpuFreqSnapshot | None: ...
    def virtual_memory(self) -> VirtualMemorySnapshot | None: ...
    def swap_memory(self) -> SwapSnapshot | None: ...
    def disk_free_bytes(self, mountpoint: str) -> int | None: ...
    def boot_time(self) -> float | None: ...


class DefaultPsutilAdapter:
    """Production psutil adapter querying the live host OS."""

    def cpu_count_logical(self) -> int | None:
        count = psutil.cpu_count(logical=True)
        return int(count) if count is not None else None

    def cpu_count_physical(self) -> int | None:
        count = psutil.cpu_count(logical=False)
        return int(count) if count is not None else None

    def cpu_freq(self) -> CpuFreqSnapshot | None:
        try:
            freq = psutil.cpu_freq()
        except (OSError, NotImplementedError):
            return None
        if freq is None:
            return None
        return CpuFreqSnapshot(
            current=round(float(freq.current), 2) if freq.current else None,
            min=round(float(freq.min), 2) if freq.min else None,
            max=round(float(freq.max), 2) if freq.max else None,
        )

    def virtual_memory(self) -> VirtualMemorySnapshot | None:
        try:
            vm = psutil.virtual_memory()
            return VirtualMemorySnapshot(
                total=int(vm.total),
                available=int(vm.available),
                used=int(vm.used),
                percent=float(vm.percent),
            )
        except (OSError, RuntimeError):
            return None

    def swap_memory(self) -> SwapSnapshot | None:
        try:
            sm = psutil.swap_memory()
            return SwapSnapshot(total=int(sm.total), used=int(sm.used))
        except (OSError, RuntimeError):
            return None

    def disk_free_bytes(self, mountpoint: str) -> int | None:
        try:
            usage = psutil.disk_usage(mountpoint)
            return int(usage.free)
        except OSError:
            return None

    def boot_time(self) -> float | None:
        try:
            return float(psutil.boot_time())
        except OSError:
            return None


def _default_uname() -> tuple[str, str, str, str, str]:
    info = platform.uname()
    return (info.system, info.node, info.release, info.version, info.machine)


@dataclass
class SystemEnvironment:
    """Injectable filesystem roots and OS telemetry providers."""

    proc_root: Path = Path("/proc")
    sys_root: Path = Path("/sys")
    etc_root: Path = Path("/etc")
    psutil_adapter: PsutilAdapter = field(default_factory=DefaultPsutilAdapter)
    uname_fn: Callable[[], tuple[str, str, str, str, str]] = _default_uname


class BaseInspector:
    """Shared helper methods for all hardware domain inspectors."""

    def __init__(
        self,
        executor: CommandExecutor | None = None,
        env: SystemEnvironment | None = None,
    ) -> None:
        self.executor: CommandExecutor = executor or NullCommandExecutor()
        self.env: SystemEnvironment = env or SystemEnvironment()

    def run_command(self, tool_id: str) -> CommandResponse:
        """Execute an allow-listed command through the configured executor."""
        return self.executor.execute(tool_id)

    def read_text_file(
        self,
        base_dir: Path,
        relative_path: str,
    ) -> tuple[str | None, AvailabilityStatus, PermissionStatus]:
        """Safely read a UTF-8 file beneath `base_dir` without traversal escapes."""
        validate_sysfs_relative_path(relative_path)
        resolved_base = base_dir.resolve()
        candidate = (resolved_base / relative_path).resolve()
        if not candidate.is_relative_to(resolved_base):
            raise SecurityViolationError(
                "Resolved path escapes allowed system directory",
                details={"relative_path": relative_path},
            )

        try:
            content = candidate.read_text(encoding="utf-8", errors="replace").strip()
            return content, AvailabilityStatus.AVAILABLE, PermissionStatus.GRANTED
        except PermissionError:
            return None, AvailabilityStatus.PERMISSION_DENIED, PermissionStatus.DENIED
        except FileNotFoundError:
            return None, AvailabilityStatus.UNAVAILABLE, PermissionStatus.NOT_APPLICABLE
        except OSError:
            return None, AvailabilityStatus.UNAVAILABLE, PermissionStatus.NOT_APPLICABLE

    @staticmethod
    def make_evidence(
        field_name: str,
        *,
        value_summary: str | None,
        source: str,
        availability: AvailabilityStatus,
        permission: PermissionStatus = PermissionStatus.GRANTED,
        confidence: ConfidenceLevel = ConfidenceLevel.CONFIRMED,
        notes: str | None = None,
    ) -> EvidenceRecord:
        return EvidenceRecord(
            field_name=field_name,
            value_summary=value_summary,
            source=source,
            collected_at=datetime.now(UTC),
            availability=availability,
            permission=permission,
            confidence=confidence,
            notes=notes,
        )
