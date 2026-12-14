"""GPU inspector using lspci and /sys/class/drm fallbacks."""

from __future__ import annotations

from app.inspectors.base import BaseInspector
from app.parsers.lspci import _classify_gpu, parse_lspci_kernel, parse_lspci_vmm
from app.schemas.common import (
    AvailabilityStatus,
    ConfidenceLevel,
    EvidenceRecord,
    PermissionStatus,
)
from app.schemas.gpu import GPUDevice, GPUInfo

_VENDOR_ID_NAMES = {
    "0x8086": "Intel Corporation",
    "0x10de": "NVIDIA Corporation",
    "0x1002": "Advanced Micro Devices, Inc. [AMD/ATI]",
}


class GPUInspector(BaseInspector):
    """Inspects graphics controllers, drivers, integrated/dedicated class, and VRAM."""

    def _read_sys_drm_vram_by_slot(self) -> dict[str, tuple[int | None, str | None, str | None]]:
        """Map PCI slot -> (vram_mb, driver, vendor_name) from `/sys/class/drm/card*`."""
        drm_dir = self.env.sys_root / "class" / "drm"
        if not drm_dir.is_dir():
            return {}

        mapping: dict[str, tuple[int | None, str | None, str | None]] = {}
        for card in sorted(drm_dir.iterdir(), key=lambda p: p.name):
            if not card.name.startswith("card") or "-" in card.name:
                continue
            uevent_raw, _, _ = self.read_text_file(
                self.env.sys_root, f"class/drm/{card.name}/device/uevent"
            )
            slot: str | None = None
            driver: str | None = None
            if uevent_raw:
                for line in uevent_raw.splitlines():
                    if line.startswith("PCI_SLOT_NAME="):
                        full_slot = line.split("=", 1)[1].strip()
                        slot = full_slot.removeprefix("0000:")
                    elif line.startswith("DRIVER="):
                        driver = line.split("=", 1)[1].strip() or None

            vendor_raw, _, _ = self.read_text_file(
                self.env.sys_root, f"class/drm/{card.name}/device/vendor"
            )
            vendor_name = _VENDOR_ID_NAMES.get((vendor_raw or "").lower())

            vram_raw, _, _ = self.read_text_file(
                self.env.sys_root, f"class/drm/{card.name}/device/mem_info_vram_total"
            )
            vram_mb: int | None = None
            if vram_raw and vram_raw.isdigit():
                vram_val = int(vram_raw) // (1024 * 1024)
                if vram_val > 0:
                    vram_mb = vram_val

            key = slot or card.name
            mapping[key] = (vram_mb, driver, vendor_name)
        return mapping

    def inspect(self) -> GPUInfo:
        evidence: list[EvidenceRecord] = []
        devices: list[GPUDevice] = []
        source_used = "unavailable"

        vmm_resp = self.run_command("lspci_vmm")
        kernel_resp = self.run_command("lspci_kernel")
        kernel_map = (
            parse_lspci_kernel(kernel_resp.stdout)
            if kernel_resp.available and kernel_resp.exit_code == 0 and kernel_resp.stdout.strip()
            else {}
        )
        drm_map = self._read_sys_drm_vram_by_slot()

        if vmm_resp.available and vmm_resp.exit_code == 0 and vmm_resp.stdout.strip():
            devices = parse_lspci_vmm(vmm_resp.stdout)
            source_used = "lspci -vmm -nn"
            for dev in devices:
                if dev.pci_slot and dev.pci_slot in kernel_map:
                    driver, pci_id, _ = kernel_map[dev.pci_slot]
                    dev.driver = driver
                    dev.pci_id = dev.pci_id or pci_id
                if dev.pci_slot and dev.pci_slot in drm_map:
                    vram_mb, drm_driver, _ = drm_map[dev.pci_slot]
                    dev.vram_mb = vram_mb
                    dev.driver = dev.driver or drm_driver
        elif drm_map:
            source_used = "/sys/class/drm"
            for slot, (vram_mb, driver, vendor_name) in drm_map.items():
                devices.append(
                    GPUDevice(
                        pci_slot=slot if ":" in slot else None,
                        manufacturer=vendor_name,
                        model=None,
                        gpu_class=_classify_gpu("VGA compatible controller", vendor_name, None),
                        vram_mb=vram_mb,
                        driver=driver,
                    )
                )

        if devices:
            summary = ", ".join(
                f"{d.manufacturer or ''} {d.model or d.pci_slot or 'GPU'} ({d.gpu_class})".strip()
                for d in devices
            )
            evidence.append(
                self.make_evidence(
                    "gpu.devices",
                    value_summary=summary,
                    source=source_used,
                    availability=AvailabilityStatus.AVAILABLE,
                    confidence=ConfidenceLevel.CONFIRMED,
                )
            )
            if any(d.vram_mb is not None for d in devices):
                vram_summary = ", ".join(
                    f"{d.model or d.pci_slot}: {d.vram_mb} MB"
                    for d in devices
                    if d.vram_mb is not None
                )
                evidence.append(
                    self.make_evidence(
                        "gpu.vram",
                        value_summary=vram_summary,
                        source="/sys/class/drm/*/device/mem_info_vram_total",
                        availability=AvailabilityStatus.AVAILABLE,
                        confidence=ConfidenceLevel.CONFIRMED,
                    )
                )
            else:
                evidence.append(
                    self.make_evidence(
                        "gpu.vram",
                        value_summary=None,
                        source="lspci, /sys/class/drm",
                        availability=AvailabilityStatus.UNAVAILABLE,
                        permission=PermissionStatus.NOT_APPLICABLE,
                        confidence=ConfidenceLevel.UNVERIFIED,
                        notes=(
                            "Dedicated/shared VRAM size is not exposed by lspci "
                            "or unprivileged sysfs."
                        ),
                    )
                )
        else:
            evidence.append(
                self.make_evidence(
                    "gpu.devices",
                    value_summary=None,
                    source="lspci, /sys/class/drm",
                    availability=(
                        AvailabilityStatus.TOOL_MISSING
                        if not vmm_resp.available
                        else AvailabilityStatus.UNAVAILABLE
                    ),
                    permission=PermissionStatus.NOT_APPLICABLE,
                    confidence=ConfidenceLevel.UNVERIFIED,
                    notes="No GPU controller details could be verified.",
                )
            )

        return GPUInfo(devices=devices, evidence=evidence)
