"""Parser for `lsblk -J` storage topology output."""

from __future__ import annotations

import json
from typing import Any

from app.core.errors import ParseError
from app.schemas.storage import DiskType, PartitionInfo, StorageDevice, TransportType

_BYTES_PER_GB = 1024**3


def _to_bool_rotational(value: Any) -> bool | None:
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value != 0
    if isinstance(value, str):
        stripped = value.strip().lower()
        if stripped in {"1", "true"}:
            return True
        if stripped in {"0", "false"}:
            return False
    return None


def _to_gb(size_raw: Any) -> float | None:
    if isinstance(size_raw, (int, float)):
        return round(float(size_raw) / _BYTES_PER_GB, 2)
    if isinstance(size_raw, str) and size_raw.strip().isdigit():
        return round(int(size_raw.strip()) / _BYTES_PER_GB, 2)
    return None


def _infer_transport(name: str, tran: str | None) -> TransportType:
    tran_low = (tran or "").strip().lower()
    name_low = name.strip().lower()
    if tran_low == "nvme" or name_low.startswith("nvme"):
        return "nvme"
    if tran_low == "sata":
        return "sata"
    if tran_low == "usb":
        return "usb"
    if tran_low == "mmc" or name_low.startswith("mmcblk"):
        return "mmc"
    if tran_low == "virtio" or name_low.startswith("vd"):
        return "virtio"
    return "unknown"


def _infer_disk_type(name: str, transport: TransportType, rotational: bool | None) -> DiskType:
    if transport == "mmc" or name.lower().startswith("mmcblk"):
        return "emmc"
    if transport == "nvme":
        return "ssd"
    if rotational is False:
        return "ssd"
    if rotational is True:
        return "hdd"
    return "unknown"


def _collect_partitions(node: dict[str, Any], out: list[PartitionInfo]) -> None:
    children = node.get("children")
    if not isinstance(children, list):
        return
    for child in children:
        if not isinstance(child, dict):
            continue
        child_type = str(child.get("type", "")).lower()
        name = str(child.get("name", "")).strip()
        if child_type in {"part", "crypt", "lvm"} and name:
            mountpoint = child.get("mountpoint")
            fstype = child.get("fstype")
            out.append(
                PartitionInfo(
                    name=name,
                    filesystem=str(fstype).strip() if fstype else None,
                    size_gb=_to_gb(child.get("size")),
                    mountpoint=str(mountpoint).strip() if mountpoint else None,
                )
            )
        _collect_partitions(child, out)


def parse_lsblk_json(raw: str) -> list[StorageDevice]:
    """Parse `lsblk -J -b` output into a list of `StorageDevice` entries."""
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ParseError("Invalid JSON from lsblk -J", details={"error": str(exc)}) from exc

    blockdevices = payload.get("blockdevices")
    if not isinstance(blockdevices, list):
        raise ParseError("Unexpected lsblk -J schema: missing 'blockdevices' list")

    devices: list[StorageDevice] = []
    for entry in blockdevices:
        if not isinstance(entry, dict):
            continue
        dev_type = str(entry.get("type", "")).lower()
        if dev_type != "disk":
            continue
        name = str(entry.get("name", "")).strip()
        if not name or name.startswith(("loop", "zram", "ram")):
            continue

        model_raw = entry.get("model")
        model = str(model_raw).strip() if model_raw else None
        rotational = _to_bool_rotational(entry.get("rota"))
        transport = _infer_transport(name, entry.get("tran"))
        disk_type = _infer_disk_type(name, transport, rotational)

        partitions: list[PartitionInfo] = []
        _collect_partitions(entry, partitions)

        devices.append(
            StorageDevice(
                name=name,
                model=model or None,
                size_gb=_to_gb(entry.get("size")),
                disk_type=disk_type,
                transport=transport,
                rotational=rotational,
                partitions=partitions,
            )
        )

    return devices
