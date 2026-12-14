"""Storage inspector using lsblk JSON with /sys/block and psutil free-space fallbacks."""

from __future__ import annotations

from app.core.errors import ParseError
from app.inspectors.base import BaseInspector
from app.parsers.lsblk import _infer_disk_type, _infer_transport, parse_lsblk_json
from app.schemas.common import (
    AvailabilityStatus,
    ConfidenceLevel,
    EvidenceRecord,
    PermissionStatus,
)
from app.schemas.storage import StorageDevice, StorageInfo

_SECTOR_BYTES = 512
_BYTES_PER_GB = 1024**3


class StorageInspector(BaseInspector):
    """Inspects physical disks, NVMe/SATA classification, partitions, and free space."""

    def _inspect_sys_block_fallback(self) -> list[StorageDevice]:
        block_dir = self.env.sys_root / "block"
        if not block_dir.is_dir():
            return []

        devices: list[StorageDevice] = []
        for entry in sorted(block_dir.iterdir(), key=lambda p: p.name):
            name = entry.name
            if name.startswith(("loop", "zram", "ram", "dm-")):
                continue

            model_raw, _, _ = self.read_text_file(self.env.sys_root, f"block/{name}/device/model")
            rota_raw, _, _ = self.read_text_file(
                self.env.sys_root, f"block/{name}/queue/rotational"
            )
            size_raw, _, _ = self.read_text_file(self.env.sys_root, f"block/{name}/size")

            rotational: bool | None = None
            if rota_raw in {"0", "1"}:
                rotational = rota_raw == "1"

            size_gb: float | None = None
            if size_raw and size_raw.isdigit():
                size_gb = round((int(size_raw) * _SECTOR_BYTES) / _BYTES_PER_GB, 2)

            transport = _infer_transport(name, None)
            disk_type = _infer_disk_type(name, transport, rotational)
            devices.append(
                StorageDevice(
                    name=name,
                    model=model_raw or None,
                    size_gb=size_gb,
                    disk_type=disk_type,
                    transport=transport,
                    rotational=rotational,
                )
            )
        return devices

    def inspect(self) -> StorageInfo:
        evidence: list[EvidenceRecord] = []
        devices: list[StorageDevice] = []
        source_used = "unavailable"

        lsblk_resp = self.run_command("lsblk_json")
        if lsblk_resp.available and lsblk_resp.exit_code == 0 and lsblk_resp.stdout.strip():
            try:
                devices = parse_lsblk_json(lsblk_resp.stdout)
                source_used = "lsblk -J"
            except ParseError:
                devices = []

        if not devices:
            devices = self._inspect_sys_block_fallback()
            if devices:
                source_used = "/sys/block"

        # Enrich mounted partitions with live available space via psutil adapter
        seen_mounts: set[str] = set()
        total_available = 0.0
        has_available = False
        for dev in devices:
            for part in dev.partitions:
                if not part.mountpoint:
                    continue
                free_bytes = self.env.psutil_adapter.disk_free_bytes(part.mountpoint)
                if free_bytes is not None:
                    avail_gb = round(free_bytes / _BYTES_PER_GB, 2)
                    part.available_gb = avail_gb
                    if part.mountpoint not in seen_mounts:
                        seen_mounts.add(part.mountpoint)
                        total_available += avail_gb
                        has_available = True

        total_capacity = (
            round(sum(d.size_gb for d in devices if d.size_gb is not None), 2)
            if any(d.size_gb is not None for d in devices)
            else None
        )

        if devices:
            summary = ", ".join(
                f"{d.name} ({d.transport}/{d.disk_type}, {d.size_gb} GiB)" for d in devices
            )
            evidence.append(
                self.make_evidence(
                    "storage.devices",
                    value_summary=summary,
                    source=source_used,
                    availability=AvailabilityStatus.AVAILABLE,
                    confidence=ConfidenceLevel.CONFIRMED,
                )
            )
        else:
            evidence.append(
                self.make_evidence(
                    "storage.devices",
                    value_summary=None,
                    source="lsblk -J, /sys/block",
                    availability=(
                        AvailabilityStatus.TOOL_MISSING
                        if not lsblk_resp.available
                        else AvailabilityStatus.UNAVAILABLE
                    ),
                    permission=PermissionStatus.NOT_APPLICABLE,
                    confidence=ConfidenceLevel.UNVERIFIED,
                    notes="No physical block devices could be verified.",
                )
            )

        return StorageInfo(
            devices=devices,
            total_capacity_gb=total_capacity,
            total_available_gb=round(total_available, 2) if has_available else None,
            evidence=evidence,
        )
