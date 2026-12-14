"""System and OS platform inspector."""

from __future__ import annotations

import time

from app.inspectors.base import BaseInspector
from app.parsers.system import ParsedOSRelease, parse_os_release, parse_proc_uptime
from app.schemas.common import (
    AvailabilityStatus,
    ConfidenceLevel,
    EvidenceRecord,
    PermissionStatus,
)
from app.schemas.system import SystemInfo


class SystemInspector(BaseInspector):
    """Inspects Linux distribution, kernel version, architecture, hostname, and uptime."""

    def inspect(self) -> SystemInfo:
        evidence: list[EvidenceRecord] = []

        os_raw, os_avail, os_perm = self.read_text_file(self.env.etc_root, "os-release")
        os_parsed = parse_os_release(os_raw) if os_raw else ParsedOSRelease()

        if os_raw:
            evidence.append(
                self.make_evidence(
                    "system.os_release",
                    value_summary=os_parsed.pretty_name or os_parsed.name,
                    source="/etc/os-release",
                    availability=AvailabilityStatus.AVAILABLE,
                    confidence=ConfidenceLevel.CONFIRMED,
                )
            )
        else:
            evidence.append(
                self.make_evidence(
                    "system.os_release",
                    value_summary=None,
                    source="/etc/os-release",
                    availability=os_avail,
                    permission=os_perm,
                    confidence=ConfidenceLevel.UNVERIFIED,
                    notes="Linux /etc/os-release not found.",
                )
            )

        _, nodename, release, version, machine = self.env.uname_fn()
        evidence.append(
            self.make_evidence(
                "system.kernel",
                value_summary=f"kernel={release or 'unknown'}, arch={machine or 'unknown'}",
                source="uname",
                availability=(
                    AvailabilityStatus.AVAILABLE if release else AvailabilityStatus.UNAVAILABLE
                ),
                confidence=(ConfidenceLevel.CONFIRMED if release else ConfidenceLevel.UNVERIFIED),
            )
        )

        uptime_raw, _, _ = self.read_text_file(self.env.proc_root, "uptime")
        uptime_seconds = parse_proc_uptime(uptime_raw) if uptime_raw else None
        uptime_source = "/proc/uptime"
        if uptime_seconds is None:
            boot_ts = self.env.psutil_adapter.boot_time()
            if boot_ts is not None:
                uptime_seconds = round(max(0.0, time.time() - boot_ts), 1)
                uptime_source = "psutil.boot_time"

        evidence.append(
            self.make_evidence(
                "system.uptime",
                value_summary=f"{uptime_seconds}s" if uptime_seconds is not None else None,
                source=uptime_source,
                availability=(
                    AvailabilityStatus.AVAILABLE
                    if uptime_seconds is not None
                    else AvailabilityStatus.UNAVAILABLE
                ),
                permission=PermissionStatus.GRANTED,
                confidence=(
                    ConfidenceLevel.CONFIRMED
                    if uptime_seconds is not None
                    else ConfidenceLevel.UNVERIFIED
                ),
            )
        )

        return SystemInfo(
            distro_name=os_parsed.name,
            distro_version=os_parsed.version,
            distro_pretty_name=os_parsed.pretty_name,
            kernel_release=release or None,
            kernel_version=version or None,
            architecture=machine or None,
            hostname=nodename or None,
            uptime_seconds=uptime_seconds,
            evidence=evidence,
        )
