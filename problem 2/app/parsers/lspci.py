"""Parsers for `lspci -vmm -nn` and `lspci -nnk` GPU detection."""

from __future__ import annotations

import re

from app.schemas.gpu import GPUClass, GPUDevice

_GPU_CLASS_KEYWORDS = (
    "vga compatible controller",
    "3d controller",
    "display controller",
)
_PCI_ID_RE = re.compile(r"\[([0-9a-fA-F]{4}:[0-9a-fA-F]{4})\]")
_TRAILING_ID_STRIP_RE = re.compile(r"\s*\[[0-9a-fA-F]{4}(?::[0-9a-fA-F]{4})?\]\s*$")


def _clean_pci_label(raw: str | None) -> str | None:
    if not raw:
        return None
    cleaned = _TRAILING_ID_STRIP_RE.sub("", raw).strip()
    return cleaned or None


def _classify_gpu(pci_class: str, vendor: str | None, model: str | None) -> GPUClass:
    cls_low = pci_class.lower()
    vendor_low = (vendor or "").lower()
    model_low = (model or "").lower()

    if "3d controller" in cls_low:
        return "dedicated"

    if "nvidia" in vendor_low:
        return "dedicated"

    if "intel" in vendor_low:
        if any(token in model_low for token in ("arc a", "arc b", "dg1", "dg2")):
            return "dedicated"
        if any(token in model_low for token in ("uhd", "iris", "hd graphics", "xe")):
            return "integrated"
        return "integrated"

    if "amd" in vendor_low or "advanced micro devices" in vendor_low:
        if any(
            token in model_low
            for token in (
                "renoir",
                "cezanne",
                "barcelo",
                "rembrandt",
                "phoenix",
                "hawk point",
                "strix",
                "picasso",
                "raven",
                "vega",
                "radeon graphics",
            )
        ):
            return "integrated"
        if any(token in model_low for token in ("radeon rx", "radeon pro", "navi", "instinct")):
            return "dedicated"

    return "unknown"


def parse_lspci_vmm(raw: str) -> list[GPUDevice]:
    """Parse `lspci -vmm -nn` blocks into GPU devices."""
    stanzas = [block.strip() for block in re.split(r"\n\s*\n", raw.strip()) if block.strip()]
    devices: list[GPUDevice] = []

    for block in stanzas:
        fields: dict[str, str] = {}
        for line in block.splitlines():
            if ":" not in line:
                continue
            k, v = line.split(":", 1)
            fields[k.strip()] = v.strip()

        pci_class = fields.get("Class", "")
        if not any(keyword in pci_class.lower() for keyword in _GPU_CLASS_KEYWORDS):
            continue

        vendor_raw = fields.get("Vendor")
        device_raw = fields.get("Device")
        vendor = _clean_pci_label(vendor_raw)
        model = _clean_pci_label(device_raw)

        vendor_id_match = re.search(r"\[([0-9a-fA-F]{4})\]", vendor_raw or "")
        device_id_match = re.search(r"\[([0-9a-fA-F]{4})\]", device_raw or "")
        pci_id = (
            f"{vendor_id_match.group(1)}:{device_id_match.group(1)}".lower()
            if vendor_id_match and device_id_match
            else None
        )

        devices.append(
            GPUDevice(
                pci_slot=fields.get("Slot") or None,
                manufacturer=vendor,
                model=model,
                gpu_class=_classify_gpu(pci_class, vendor, model),
                pci_id=pci_id,
            )
        )

    return devices


def parse_lspci_kernel(raw: str) -> dict[str, tuple[str | None, str | None, str | None]]:
    """Parse `lspci -nnk` returning slot -> (driver, pci_id, summary_line)."""
    result: dict[str, tuple[str | None, str | None, str | None]] = {}
    current_slot: str | None = None
    current_pci_id: str | None = None
    current_summary: str | None = None
    current_driver: str | None = None

    def flush() -> None:
        if current_slot is not None:
            result[current_slot] = (current_driver, current_pci_id, current_summary)

    for line in raw.splitlines():
        if not line.strip():
            continue
        if not line[0].isspace():
            flush()
            parts = line.split(" ", 1)
            current_slot = parts[0].strip()
            current_summary = parts[1].strip() if len(parts) > 1 else None
            id_match = _PCI_ID_RE.search(line)
            current_pci_id = id_match.group(1).lower() if id_match else None
            current_driver = None
        elif current_slot is not None:
            stripped = line.strip()
            if stripped.lower().startswith("kernel driver in use:"):
                current_driver = stripped.split(":", 1)[1].strip() or None

    flush()
    return result
