"""Parsers for lscpu (JSON/text) and /proc/cpuinfo."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any

from app.core.errors import ParseError


@dataclass(frozen=True)
class ParsedCPU:
    """Intermediate normalized CPU metrics extracted from raw system output."""

    manufacturer: str | None = None
    model: str | None = None
    architecture: str | None = None
    physical_cores: int | None = None
    logical_cores: int | None = None
    min_freq_mhz: float | None = None
    current_freq_mhz: float | None = None
    max_freq_mhz: float | None = None
    virtualization_supported: bool | None = None
    virtualization_type: str | None = None


def _parse_int(value: str | None) -> int | None:
    if not value:
        return None
    match = re.search(r"\d+", value.strip())
    return int(match.group(0)) if match else None


def _parse_float(value: str | None) -> float | None:
    if not value:
        return None
    normalized = value.strip().replace(",", ".")
    match = re.search(r"\d+(?:\.\d+)?", normalized)
    return float(match.group(0)) if match else None


def _flatten_lscpu_nodes(nodes: list[dict[str, Any]], mapping: dict[str, str]) -> None:
    for node in nodes:
        field = str(node.get("field", "")).strip().rstrip(":").lower()
        data = node.get("data")
        if field and data is not None and field not in mapping:
            mapping[field] = str(data).strip()
        children = node.get("children")
        if isinstance(children, list):
            _flatten_lscpu_nodes(children, mapping)


def _cpu_from_field_map(fields: dict[str, str]) -> ParsedCPU:
    logical = _parse_int(fields.get("cpu(s)"))
    cores_per_socket = _parse_int(fields.get("core(s) per socket"))
    sockets = _parse_int(fields.get("socket(s)")) or 1
    physical = cores_per_socket * sockets if cores_per_socket is not None else None

    virt_raw = fields.get("virtualization")
    virt_type = virt_raw if virt_raw and virt_raw.lower() not in {"none", "not supported"} else None
    virt_supported: bool | None = True if virt_type else None
    if virt_supported is None:
        flags = fields.get("flags", "").lower().split()
        if "vmx" in flags:
            virt_supported = True
            virt_type = "VT-x"
        elif "svm" in flags:
            virt_supported = True
            virt_type = "AMD-V"

    return ParsedCPU(
        manufacturer=fields.get("vendor id") or None,
        model=fields.get("model name") or None,
        architecture=fields.get("architecture") or None,
        physical_cores=physical,
        logical_cores=logical,
        min_freq_mhz=_parse_float(fields.get("cpu min mhz")),
        current_freq_mhz=_parse_float(fields.get("cpu mhz")),
        max_freq_mhz=_parse_float(fields.get("cpu max mhz")),
        virtualization_supported=virt_supported,
        virtualization_type=virt_type,
    )


def parse_lscpu_json(raw: str) -> ParsedCPU:
    """Parse `lscpu -J` JSON output into a `ParsedCPU` record."""
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ParseError("Invalid JSON from lscpu -J", details={"error": str(exc)}) from exc

    nodes = payload.get("lscpu")
    if not isinstance(nodes, list):
        raise ParseError("Unexpected lscpu -J schema: missing 'lscpu' list")

    mapping: dict[str, str] = {}
    _flatten_lscpu_nodes(nodes, mapping)
    return _cpu_from_field_map(mapping)


def parse_lscpu_text(raw: str) -> ParsedCPU:
    """Parse plain-text `lscpu` key-value output."""
    mapping: dict[str, str] = {}
    for line in raw.splitlines():
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        clean_key = key.strip().lower()
        clean_val = value.strip()
        if clean_key and clean_val and clean_key not in mapping:
            mapping[clean_key] = clean_val
    return _cpu_from_field_map(mapping)


def parse_proc_cpuinfo(raw: str) -> ParsedCPU:
    """Parse `/proc/cpuinfo` stanzas into a `ParsedCPU` record."""
    stanzas = [block.strip() for block in re.split(r"\n\s*\n", raw.strip()) if block.strip()]
    if not stanzas:
        return ParsedCPU()

    vendor: str | None = None
    model: str | None = None
    freq_values: list[float] = []
    flags_set: set[str] = set()
    core_pairs: set[tuple[str, str]] = set()
    reported_cpu_cores: int | None = None
    logical_count = 0

    for block in stanzas:
        kv: dict[str, str] = {}
        for line in block.splitlines():
            if ":" not in line:
                continue
            k, v = line.split(":", 1)
            kv[k.strip().lower()] = v.strip()

        if "processor" in kv:
            logical_count += 1
        vendor = vendor or kv.get("vendor_id") or kv.get("cpu implementer")
        model = model or kv.get("model name") or kv.get("hardware")

        if mhz := _parse_float(kv.get("cpu mhz")):
            freq_values.append(mhz)

        if "flags" in kv:
            flags_set.update(kv["flags"].lower().split())
        elif "features" in kv:
            flags_set.update(kv["features"].lower().split())

        if "physical id" in kv and "core id" in kv:
            core_pairs.add((kv["physical id"], kv["core id"]))
        if reported_cpu_cores is None:
            reported_cpu_cores = _parse_int(kv.get("cpu cores"))

    physical_cores: int | None = None
    if core_pairs:
        physical_cores = len(core_pairs)
    elif reported_cpu_cores is not None:
        physical_cores = reported_cpu_cores

    virt_supported: bool | None = None
    virt_type: str | None = None
    if "vmx" in flags_set:
        virt_supported = True
        virt_type = "VT-x"
    elif "svm" in flags_set:
        virt_supported = True
        virt_type = "AMD-V"

    avg_freq = round(sum(freq_values) / len(freq_values), 2) if freq_values else None
    return ParsedCPU(
        manufacturer=vendor or None,
        model=model or None,
        physical_cores=physical_cores,
        logical_cores=logical_count or None,
        current_freq_mhz=avg_freq,
        virtualization_supported=virt_supported,
        virtualization_type=virt_type,
    )
