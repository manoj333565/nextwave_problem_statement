"""Hardware domain inspectors and dependency-injection interfaces."""

from app.inspectors.base import (
    BaseInspector,
    CommandExecutor,
    CommandResponse,
    CpuFreqSnapshot,
    DefaultPsutilAdapter,
    NullCommandExecutor,
    PsutilAdapter,
    SwapSnapshot,
    SystemEnvironment,
    VirtualMemorySnapshot,
)
from app.inspectors.cpu import CPUInspector
from app.inspectors.gpu import GPUInspector
from app.inspectors.memory import MemoryInspector
from app.inspectors.motherboard import MotherboardInspector
from app.inspectors.storage import StorageInspector
from app.inspectors.system import SystemInspector

__all__ = [
    "BaseInspector",
    "CPUInspector",
    "CommandExecutor",
    "CommandResponse",
    "CpuFreqSnapshot",
    "DefaultPsutilAdapter",
    "GPUInspector",
    "MemoryInspector",
    "MotherboardInspector",
    "NullCommandExecutor",
    "PsutilAdapter",
    "StorageInspector",
    "SwapSnapshot",
    "SystemEnvironment",
    "SystemInspector",
    "VirtualMemorySnapshot",
]
