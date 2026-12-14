"""Declarative allow-listed domain inspection tool definitions for the AI agent."""

from __future__ import annotations

from dataclasses import dataclass

from app.schemas.common import HardwareDomain


@dataclass(frozen=True)
class DomainToolSpec:
    """High-level read-only inspection tool exposed to the LangGraph agent."""

    name: str
    domains: tuple[HardwareDomain, ...]
    description: str
    read_only: bool = True


DOMAIN_TOOLS: dict[str, DomainToolSpec] = {
    "inspect_cpu": DomainToolSpec(
        name="inspect_cpu",
        domains=(HardwareDomain.CPU,),
        description=(
            "Inspect CPU manufacturer, model, architecture, physical/logical core counts, "
            "frequencies, and hardware virtualization support."
        ),
    ),
    "inspect_memory": DomainToolSpec(
        name="inspect_memory",
        domains=(HardwareDomain.MEMORY,),
        description=(
            "Inspect RAM capacity, current utilization, swap, installed DIMM modules, "
            "slot counts, and board maximum supported memory when permissions allow."
        ),
    ),
    "inspect_storage": DomainToolSpec(
        name="inspect_storage",
        domains=(HardwareDomain.STORAGE,),
        description=(
            "Inspect physical disks, NVMe/SATA/eMMC classification, partitions, "
            "filesystems, mountpoints, and available disk space."
        ),
    ),
    "inspect_gpu": DomainToolSpec(
        name="inspect_gpu",
        domains=(HardwareDomain.GPU,),
        description=(
            "Inspect GPU manufacturer, model, integrated/dedicated classification, "
            "kernel driver, and VRAM when exposed by the kernel."
        ),
    ),
    "inspect_motherboard": DomainToolSpec(
        name="inspect_motherboard",
        domains=(HardwareDomain.MOTHERBOARD,),
        description=(
            "Inspect motherboard vendor, model, system vendor, and BIOS/UEFI version and date."
        ),
    ),
    "inspect_system": DomainToolSpec(
        name="inspect_system",
        domains=(HardwareDomain.SYSTEM,),
        description=(
            "Inspect Linux distribution, kernel version, architecture, hostname, and uptime."
        ),
    ),
    "inspect_all_hardware": DomainToolSpec(
        name="inspect_all_hardware",
        domains=(
            HardwareDomain.CPU,
            HardwareDomain.MEMORY,
            HardwareDomain.STORAGE,
            HardwareDomain.GPU,
            HardwareDomain.MOTHERBOARD,
            HardwareDomain.SYSTEM,
        ),
        description=(
            "Inspect all hardware domains (CPU, memory, storage, GPU, motherboard/BIOS, system)."
        ),
    ),
}
