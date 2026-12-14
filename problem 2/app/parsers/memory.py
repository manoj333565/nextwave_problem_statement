"""Parsers for `free -b`, `/proc/meminfo`, and `dmidecode -t memory`."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from app.schemas.memory import MemoryModule

_BYTES_PER_GB = 1024**3


@dataclass(frozen=True)
class ParsedMemoryTotals:
    """Memory usage totals in bytes."""

    total_bytes: int | None = None
    used_bytes: int | None = None
    available_bytes: int | None = None
    swap_total_bytes: int | None = None
    swap_used_bytes: int | None = None


@dataclass(frozen=True)
class ParsedDMIMemory:
    """Physical memory array and DIMM module details from `dmidecode -t memory`."""

    max_capacity_gb: float | None = None
    slots_total: int | None = None
    modules: list[MemoryModule] = field(default_factory=list)


def _parse_size_to_gb(raw_size: str | None) -> float | None:
    if not raw_size:
        return None
    low = raw_size.strip().lower()
    if any(token in low for token in ("no module", "not installed", "unknown", "none")):
        return None
    match = re.match(r"^(\d+(?:\.\d+)?)\s*(gb|gib|mb|mib|tb|tib|kb|kib)$", low)
    if not match:
        return None
    value = float(match.group(1))
    unit = match.group(2)
    if unit in {"gb", "gib"}:
        return round(value, 2)
    if unit in {"mb", "mib"}:
        return round(value / 1024.0, 2)
    if unit in {"tb", "tib"}:
        return round(value * 1024.0, 2)
    return round(value / (1024.0 * 1024.0), 4)


def _parse_speed_mts(raw_speed: str | None) -> int | None:
    if not raw_speed:
        return None
    low = raw_speed.strip().lower()
    if "unknown" in low:
        return None
    match = re.search(r"(\d+)\s*(?:mt/s|mhz)", low)
    return int(match.group(1)) if match else None


def parse_free_bytes(raw: str) -> ParsedMemoryTotals:
    """Parse `free -b` tabular output."""
    total_b: int | None = None
    used_b: int | None = None
    avail_b: int | None = None
    swap_total_b: int | None = None
    swap_used_b: int | None = None

    for line in raw.splitlines():
        parts = line.split()
        if not parts:
            continue
        label = parts[0].rstrip(":").lower()
        if label == "mem" and len(parts) >= 4:
            total_b = int(parts[1]) if parts[1].isdigit() else None
            used_b = int(parts[2]) if parts[2].isdigit() else None
            if len(parts) >= 7 and parts[6].isdigit():
                avail_b = int(parts[6])
            elif parts[3].isdigit():
                avail_b = int(parts[3])
        elif label == "swap" and len(parts) >= 3:
            swap_total_b = int(parts[1]) if parts[1].isdigit() else None
            swap_used_b = int(parts[2]) if parts[2].isdigit() else None

    return ParsedMemoryTotals(
        total_bytes=total_b,
        used_bytes=used_b,
        available_bytes=avail_b,
        swap_total_bytes=swap_total_b,
        swap_used_bytes=swap_used_b,
    )


def parse_proc_meminfo(raw: str) -> ParsedMemoryTotals:
    """Parse `/proc/meminfo` (values reported in kB)."""
    kb_map: dict[str, int] = {}
    for line in raw.splitlines():
        if ":" not in line:
            continue
        key, rest = line.split(":", 1)
        match = re.search(r"\d+", rest)
        if match:
            kb_map[key.strip()] = int(match.group(0))

    total_kb = kb_map.get("MemTotal")
    avail_kb = kb_map.get("MemAvailable")
    if avail_kb is None and "MemFree" in kb_map:
        avail_kb = kb_map["MemFree"] + kb_map.get("Buffers", 0) + kb_map.get("Cached", 0)

    total_b = total_kb * 1024 if total_kb is not None else None
    avail_b = avail_kb * 1024 if avail_kb is not None else None
    used_b = max(0, total_b - avail_b) if (total_b is not None and avail_b is not None) else None

    swap_total_kb = kb_map.get("SwapTotal")
    swap_free_kb = kb_map.get("SwapFree")
    swap_total_b = swap_total_kb * 1024 if swap_total_kb is not None else None
    swap_used_b = (
        max(0, (swap_total_kb - swap_free_kb) * 1024)
        if (swap_total_kb is not None and swap_free_kb is not None)
        else None
    )

    return ParsedMemoryTotals(
        total_bytes=total_b,
        used_bytes=used_b,
        available_bytes=avail_b,
        swap_total_bytes=swap_total_b,
        swap_used_bytes=swap_used_b,
    )


def parse_dmidecode_memory(raw: str) -> ParsedDMIMemory:
    """Parse `dmidecode -t memory` for slot counts, max capacity, and DIMM specs."""
    blocks = re.split(r"\nHandle\s+0x[0-9A-Fa-f]+", raw)
    max_cap_gb: float | None = None
    slots_total: int | None = None
    device_blocks_seen = 0
    modules: list[MemoryModule] = []

    for block in blocks:
        lines = [line.rstrip() for line in block.splitlines() if line.strip()]
        if not lines:
            continue
        kv: dict[str, str] = {}
        is_array = any("Physical Memory Array" in line for line in lines)
        is_device = any(line.strip() == "Memory Device" for line in lines)

        for line in lines:
            if ":" not in line:
                continue
            k, v = line.split(":", 1)
            kv[k.strip()] = v.strip()

        if is_array:
            cap = _parse_size_to_gb(kv.get("Maximum Capacity"))
            if cap is not None:
                max_cap_gb = (max_cap_gb or 0.0) + cap
            num_devices = kv.get("Number Of Devices")
            if num_devices and num_devices.isdigit():
                slots_total = (slots_total or 0) + int(num_devices)

        if is_device:
            device_blocks_seen += 1
            size_gb = _parse_size_to_gb(kv.get("Size"))
            if size_gb is None or size_gb <= 0:
                continue
            locator = kv.get("Locator") or kv.get("Bank Locator") or f"DIMM-{device_blocks_seen}"
            mem_type = kv.get("Type")
            if mem_type and mem_type.lower() in {"unknown", "other"}:
                mem_type = None
            speed = _parse_speed_mts(kv.get("Configured Memory Speed")) or _parse_speed_mts(
                kv.get("Speed")
            )
            manufacturer = kv.get("Manufacturer")
            if manufacturer and manufacturer.lower() in {"unknown", "not specified", "no dimm"}:
                manufacturer = None
            part_number = kv.get("Part Number")
            if part_number and part_number.lower() in {"unknown", "not specified", "none"}:
                part_number = None
            form_factor = kv.get("Form Factor")
            if form_factor and form_factor.lower() == "unknown":
                form_factor = None

            modules.append(
                MemoryModule(
                    slot_locator=locator,
                    size_gb=size_gb,
                    memory_type=mem_type,
                    speed_mts=speed,
                    form_factor=form_factor,
                    manufacturer=manufacturer,
                    part_number=part_number,
                )
            )

    if slots_total is None and device_blocks_seen > 0:
        slots_total = device_blocks_seen

    return ParsedDMIMemory(
        max_capacity_gb=max_cap_gb,
        slots_total=slots_total,
        modules=modules,
    )


def bytes_to_gb(num_bytes: int | None) -> float | None:
    """Convert raw byte counts to GiB rounded to 2 decimal places."""
    if num_bytes is None:
        return None
    return round(num_bytes / _BYTES_PER_GB, 2)
