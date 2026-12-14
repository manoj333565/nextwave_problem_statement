"""CPU hardware inspector with lscpu, /proc/cpuinfo, sysfs, and psutil fallbacks."""

from __future__ import annotations

from app.core.errors import ParseError
from app.inspectors.base import BaseInspector
from app.parsers.lscpu import ParsedCPU, parse_lscpu_json, parse_lscpu_text, parse_proc_cpuinfo
from app.schemas.common import (
    AvailabilityStatus,
    ConfidenceLevel,
    EvidenceRecord,
    PermissionStatus,
)
from app.schemas.cpu import CPUInfo


class CPUInspector(BaseInspector):
    """Inspects CPU model, vendor, architecture, cores, frequencies, and virtualization."""

    def _read_sysfs_freq_mhz(self, filename: str) -> float | None:
        raw, avail, _ = self.read_text_file(
            self.env.sys_root, f"devices/system/cpu/cpu0/cpufreq/{filename}"
        )
        if avail != AvailabilityStatus.AVAILABLE or not raw or not raw.isdigit():
            return None
        return round(int(raw) / 1000.0, 2)

    def inspect(self) -> CPUInfo:
        evidence: list[EvidenceRecord] = []
        parsed = ParsedCPU()
        primary_source = "unavailable"

        # 1. Try `lscpu -J`
        resp_json = self.run_command("lscpu_json")
        if resp_json.available and resp_json.exit_code == 0 and resp_json.stdout.strip():
            try:
                parsed = parse_lscpu_json(resp_json.stdout)
                primary_source = "lscpu -J"
            except ParseError:
                parsed = ParsedCPU()

        # 2. Fallback to plain `lscpu`
        if parsed.model is None and parsed.logical_cores is None:
            resp_text = self.run_command("lscpu_text")
            if resp_text.available and resp_text.exit_code == 0 and resp_text.stdout.strip():
                parsed = parse_lscpu_text(resp_text.stdout)
                primary_source = "lscpu"

        # 3. Fallback / enrich from `/proc/cpuinfo`
        proc_raw, proc_avail, proc_perm = self.read_text_file(self.env.proc_root, "cpuinfo")
        proc_parsed = parse_proc_cpuinfo(proc_raw) if proc_raw else ParsedCPU()
        if parsed.model is None and proc_parsed.model is not None:
            primary_source = "/proc/cpuinfo"

        manufacturer = parsed.manufacturer or proc_parsed.manufacturer
        model = parsed.model or proc_parsed.model
        physical_cores = (
            parsed.physical_cores
            or proc_parsed.physical_cores
            or self.env.psutil_adapter.cpu_count_physical()
        )
        logical_cores = (
            parsed.logical_cores
            or proc_parsed.logical_cores
            or self.env.psutil_adapter.cpu_count_logical()
        )

        _, _, _, _, uname_arch = self.env.uname_fn()
        architecture = parsed.architecture or (uname_arch or None)

        ps_freq = self.env.psutil_adapter.cpu_freq()
        min_freq = (
            parsed.min_freq_mhz
            or self._read_sysfs_freq_mhz("cpuinfo_min_freq")
            or (ps_freq.min if ps_freq else None)
        )
        max_freq = (
            parsed.max_freq_mhz
            or self._read_sysfs_freq_mhz("cpuinfo_max_freq")
            or (ps_freq.max if ps_freq else None)
        )
        cur_freq = (
            parsed.current_freq_mhz
            or self._read_sysfs_freq_mhz("scaling_cur_freq")
            or proc_parsed.current_freq_mhz
            or (ps_freq.current if ps_freq else None)
        )

        virt_supported = (
            parsed.virtualization_supported
            if parsed.virtualization_supported is not None
            else proc_parsed.virtualization_supported
        )
        virt_type = parsed.virtualization_type or proc_parsed.virtualization_type

        if model or logical_cores:
            evidence.append(
                self.make_evidence(
                    "cpu.identity_and_cores",
                    value_summary=(
                        f"{model or 'Unknown CPU'} ({physical_cores}/{logical_cores} cores)"
                    ),
                    source=primary_source if primary_source != "unavailable" else "psutil",
                    availability=AvailabilityStatus.AVAILABLE,
                    permission=PermissionStatus.GRANTED,
                    confidence=ConfidenceLevel.CONFIRMED,
                )
            )
        else:
            evidence.append(
                self.make_evidence(
                    "cpu.identity_and_cores",
                    value_summary=None,
                    source="lscpu, /proc/cpuinfo",
                    availability=proc_avail,
                    permission=proc_perm,
                    confidence=ConfidenceLevel.UNVERIFIED,
                    notes="CPU model and core topology unavailable from system sources.",
                )
            )

        if any(v is not None for v in (min_freq, cur_freq, max_freq)):
            evidence.append(
                self.make_evidence(
                    "cpu.frequency",
                    value_summary=f"cur={cur_freq} MHz, max={max_freq} MHz",
                    source=primary_source
                    if parsed.max_freq_mhz is not None
                    else "/sys/devices/system/cpu/cpu0/cpufreq",
                    availability=AvailabilityStatus.AVAILABLE,
                    confidence=ConfidenceLevel.CONFIRMED,
                )
            )
        else:
            evidence.append(
                self.make_evidence(
                    "cpu.frequency",
                    value_summary=None,
                    source="lscpu, sysfs cpufreq",
                    availability=AvailabilityStatus.UNAVAILABLE,
                    permission=PermissionStatus.NOT_APPLICABLE,
                    confidence=ConfidenceLevel.UNVERIFIED,
                    notes="CPU frequency scaling metrics not exposed.",
                )
            )

        evidence.append(
            self.make_evidence(
                "cpu.virtualization",
                value_summary=f"supported={virt_supported}, type={virt_type}",
                source=primary_source if parsed.virtualization_type else "/proc/cpuinfo",
                availability=(
                    AvailabilityStatus.AVAILABLE
                    if virt_supported is not None
                    else AvailabilityStatus.UNAVAILABLE
                ),
                confidence=(
                    ConfidenceLevel.CONFIRMED
                    if virt_supported is not None
                    else ConfidenceLevel.UNVERIFIED
                ),
            )
        )

        return CPUInfo(
            manufacturer=manufacturer,
            model=model,
            architecture=architecture,
            physical_cores=physical_cores,
            logical_cores=logical_cores,
            min_freq_mhz=min_freq,
            current_freq_mhz=cur_freq,
            max_freq_mhz=max_freq,
            virtualization_supported=virt_supported,
            virtualization_type=virt_type,
            evidence=evidence,
        )
