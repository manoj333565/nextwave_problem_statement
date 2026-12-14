"""Memory inspector combining free, /proc/meminfo, psutil, and permission-aware dmidecode."""

from __future__ import annotations

from app.inspectors.base import BaseInspector
from app.parsers.memory import (
    ParsedMemoryTotals,
    bytes_to_gb,
    parse_dmidecode_memory,
    parse_free_bytes,
    parse_proc_meminfo,
)
from app.schemas.common import (
    AvailabilityStatus,
    ConfidenceLevel,
    EvidenceRecord,
    PermissionStatus,
)
from app.schemas.memory import MemoryInfo, MemoryModule, SlotSummary


class MemoryInspector(BaseInspector):
    """Inspects RAM utilization, DIMM modules, slot counts, and board max capacity."""

    def inspect(self) -> MemoryInfo:
        evidence: list[EvidenceRecord] = []
        totals = ParsedMemoryTotals()
        usage_source = "unavailable"

        # 1. Primary usage metrics via `free -b`
        free_resp = self.run_command("free_bytes")
        if free_resp.available and free_resp.exit_code == 0 and free_resp.stdout.strip():
            totals = parse_free_bytes(free_resp.stdout)
            if totals.total_bytes is not None:
                usage_source = "free -b"

        # 2. Fallback to `/proc/meminfo`
        if totals.total_bytes is None:
            meminfo_raw, _, _ = self.read_text_file(self.env.proc_root, "meminfo")
            if meminfo_raw:
                totals = parse_proc_meminfo(meminfo_raw)
                if totals.total_bytes is not None:
                    usage_source = "/proc/meminfo"

        # 3. Fallback to psutil
        if totals.total_bytes is None:
            vm = self.env.psutil_adapter.virtual_memory()
            sm = self.env.psutil_adapter.swap_memory()
            if vm is not None:
                totals = ParsedMemoryTotals(
                    total_bytes=vm.total,
                    used_bytes=vm.used,
                    available_bytes=vm.available,
                    swap_total_bytes=sm.total if sm else None,
                    swap_used_bytes=sm.used if sm else None,
                )
                usage_source = "psutil.virtual_memory"

        total_gb = bytes_to_gb(totals.total_bytes)
        avail_gb = bytes_to_gb(totals.available_bytes)
        used_gb = bytes_to_gb(totals.used_bytes)
        swap_total_gb = bytes_to_gb(totals.swap_total_bytes)
        swap_used_gb = bytes_to_gb(totals.swap_used_bytes)

        util_pct: float | None = None
        if totals.total_bytes and totals.available_bytes is not None:
            util_pct = round(
                ((totals.total_bytes - totals.available_bytes) / totals.total_bytes) * 100.0,
                1,
            )
        elif totals.total_bytes and totals.used_bytes is not None:
            util_pct = round((totals.used_bytes / totals.total_bytes) * 100.0, 1)

        if total_gb is not None:
            evidence.append(
                self.make_evidence(
                    "memory.usage",
                    value_summary=f"total={total_gb} GiB, available={avail_gb} GiB",
                    source=usage_source,
                    availability=AvailabilityStatus.AVAILABLE,
                    confidence=ConfidenceLevel.CONFIRMED,
                )
            )
        else:
            evidence.append(
                self.make_evidence(
                    "memory.usage",
                    value_summary=None,
                    source="free -b, /proc/meminfo",
                    availability=AvailabilityStatus.UNAVAILABLE,
                    permission=PermissionStatus.NOT_APPLICABLE,
                    confidence=ConfidenceLevel.UNVERIFIED,
                    notes="Unable to determine installed RAM capacity.",
                )
            )

        # 4. Physical slots & max capacity via `dmidecode -t memory` (privilege-sensitive)
        modules: list[MemoryModule] = []
        memory_type: str | None = None
        slot_summary = SlotSummary()

        dmi_resp = self.run_command("dmidecode_mem")
        if not dmi_resp.available:
            evidence.append(
                self.make_evidence(
                    "memory.slots_and_capacity",
                    value_summary=None,
                    source="dmidecode -t memory",
                    availability=AvailabilityStatus.TOOL_MISSING,
                    permission=PermissionStatus.NOT_APPLICABLE,
                    confidence=ConfidenceLevel.UNVERIFIED,
                    notes=(
                        "dmidecode utility is not installed; slot count and max RAM "
                        "cannot be verified."
                    ),
                )
            )
        elif dmi_resp.permission_denied:
            evidence.append(
                self.make_evidence(
                    "memory.slots_and_capacity",
                    value_summary=None,
                    source="dmidecode -t memory",
                    availability=AvailabilityStatus.PERMISSION_DENIED,
                    permission=PermissionStatus.DENIED,
                    confidence=ConfidenceLevel.UNVERIFIED,
                    notes=(
                        "Reading SMBIOS memory tables requires elevated privileges. "
                        "Run `sudo dmidecode -t memory` manually if you wish to inspect "
                        "slots and max capacity."
                    ),
                )
            )
        elif dmi_resp.exit_code == 0 and dmi_resp.stdout.strip():
            dmi_mem = parse_dmidecode_memory(dmi_resp.stdout)
            modules = dmi_mem.modules
            types = {m.memory_type for m in modules if m.memory_type}
            memory_type = ", ".join(sorted(types)) if types else None
            slots_used = len(modules) if dmi_mem.slots_total is not None else None
            slots_free = (
                max(0, dmi_mem.slots_total - len(modules))
                if dmi_mem.slots_total is not None
                else None
            )
            slot_summary = SlotSummary(
                slots_total=dmi_mem.slots_total,
                slots_used=slots_used,
                slots_free=slots_free,
                max_capacity_gb=dmi_mem.max_capacity_gb,
            )
            has_any_dmi = any(
                v is not None
                for v in (
                    slot_summary.slots_total,
                    slot_summary.max_capacity_gb,
                    memory_type,
                )
            )
            evidence.append(
                self.make_evidence(
                    "memory.slots_and_capacity",
                    value_summary=(
                        f"slots={slots_used}/{dmi_mem.slots_total}, "
                        f"max={dmi_mem.max_capacity_gb} GB, type={memory_type}"
                    ),
                    source="dmidecode -t memory",
                    availability=(
                        AvailabilityStatus.AVAILABLE
                        if has_any_dmi
                        else AvailabilityStatus.UNAVAILABLE
                    ),
                    permission=PermissionStatus.GRANTED,
                    confidence=(
                        ConfidenceLevel.CONFIRMED if has_any_dmi else ConfidenceLevel.UNVERIFIED
                    ),
                )
            )
        else:
            evidence.append(
                self.make_evidence(
                    "memory.slots_and_capacity",
                    value_summary=None,
                    source="dmidecode -t memory",
                    availability=AvailabilityStatus.UNAVAILABLE,
                    permission=PermissionStatus.GRANTED,
                    confidence=ConfidenceLevel.UNVERIFIED,
                    notes="dmidecode returned no usable memory array metadata.",
                )
            )

        return MemoryInfo(
            total_gb=total_gb,
            available_gb=avail_gb,
            used_gb=used_gb,
            utilization_percent=util_pct,
            swap_total_gb=swap_total_gb,
            swap_used_gb=swap_used_gb,
            memory_type=memory_type,
            modules=modules,
            slot_summary=slot_summary,
            evidence=evidence,
        )
