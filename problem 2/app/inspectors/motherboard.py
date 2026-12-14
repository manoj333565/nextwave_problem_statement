"""Motherboard and BIOS inspector preferring unprivileged /sys/class/dmi/id over dmidecode."""

from __future__ import annotations

from app.inspectors.base import BaseInspector
from app.parsers.dmi import _clean, parse_dmidecode_baseboard, parse_dmidecode_bios
from app.schemas.common import (
    AvailabilityStatus,
    ConfidenceLevel,
    EvidenceRecord,
    PermissionStatus,
)
from app.schemas.motherboard import MotherboardBIOSInfo


class MotherboardInspector(BaseInspector):
    """Inspects motherboard vendor/model, system vendor, and BIOS/UEFI metadata."""

    def _read_dmi_attr(self, name: str) -> tuple[str | None, AvailabilityStatus, PermissionStatus]:
        raw, avail, perm = self.read_text_file(self.env.sys_root, f"class/dmi/id/{name}")
        return _clean(raw), avail, perm

    def inspect(self) -> MotherboardBIOSInfo:
        evidence: list[EvidenceRecord] = []

        board_vendor, _, _ = self._read_dmi_attr("board_vendor")
        board_name, _, _ = self._read_dmi_attr("board_name")
        board_version, _, _ = self._read_dmi_attr("board_version")
        sys_vendor, _, _ = self._read_dmi_attr("sys_vendor")
        product_name, _, _ = self._read_dmi_attr("product_name")
        bios_vendor, _, _ = self._read_dmi_attr("bios_vendor")
        bios_version, _, _ = self._read_dmi_attr("bios_version")
        bios_date, _, _ = self._read_dmi_attr("bios_date")

        sysfs_populated = any(
            v is not None for v in (board_vendor, board_name, sys_vendor, bios_version)
        )
        if sysfs_populated:
            evidence.append(
                self.make_evidence(
                    "motherboard.dmi_sysfs",
                    value_summary=(
                        f"{sys_vendor or board_vendor or 'Unknown'} "
                        f"{product_name or board_name or ''}, BIOS {bios_version or 'N/A'}"
                    ).strip(),
                    source="/sys/class/dmi/id",
                    availability=AvailabilityStatus.AVAILABLE,
                    permission=PermissionStatus.GRANTED,
                    confidence=ConfidenceLevel.CONFIRMED,
                )
            )

        # Fallback to `dmidecode` only for missing core sections
        need_board = board_vendor is None or board_name is None
        need_bios = bios_vendor is None or bios_version is None

        if need_board:
            bb_resp = self.run_command("dmidecode_baseboard")
            if bb_resp.available and bb_resp.exit_code == 0 and bb_resp.stdout.strip():
                parsed_bb = parse_dmidecode_baseboard(bb_resp.stdout)
                board_vendor = board_vendor or parsed_bb.manufacturer
                board_name = board_name or parsed_bb.product
                board_version = board_version or parsed_bb.version
                evidence.append(
                    self.make_evidence(
                        "motherboard.baseboard",
                        value_summary=f"{board_vendor} {board_name}".strip(),
                        source="dmidecode -t baseboard",
                        availability=AvailabilityStatus.AVAILABLE,
                        confidence=ConfidenceLevel.CONFIRMED,
                    )
                )
            elif not sysfs_populated:
                evidence.append(
                    self.make_evidence(
                        "motherboard.baseboard",
                        value_summary=None,
                        source="dmidecode -t baseboard",
                        availability=(
                            AvailabilityStatus.PERMISSION_DENIED
                            if bb_resp.permission_denied
                            else (
                                AvailabilityStatus.TOOL_MISSING
                                if not bb_resp.available
                                else AvailabilityStatus.UNAVAILABLE
                            )
                        ),
                        permission=(
                            PermissionStatus.DENIED
                            if bb_resp.permission_denied
                            else PermissionStatus.NOT_APPLICABLE
                        ),
                        confidence=ConfidenceLevel.UNVERIFIED,
                        notes="Motherboard DMI attributes unavailable without elevated privileges.",
                    )
                )

        if need_bios:
            bios_resp = self.run_command("dmidecode_bios")
            if bios_resp.available and bios_resp.exit_code == 0 and bios_resp.stdout.strip():
                parsed_bios = parse_dmidecode_bios(bios_resp.stdout)
                bios_vendor = bios_vendor or parsed_bios.vendor
                bios_version = bios_version or parsed_bios.version
                bios_date = bios_date or parsed_bios.release_date
                evidence.append(
                    self.make_evidence(
                        "motherboard.bios",
                        value_summary=f"{bios_vendor} {bios_version}".strip(),
                        source="dmidecode -t bios",
                        availability=AvailabilityStatus.AVAILABLE,
                        confidence=ConfidenceLevel.CONFIRMED,
                    )
                )
            elif not sysfs_populated:
                evidence.append(
                    self.make_evidence(
                        "motherboard.bios",
                        value_summary=None,
                        source="dmidecode -t bios",
                        availability=(
                            AvailabilityStatus.PERMISSION_DENIED
                            if bios_resp.permission_denied
                            else (
                                AvailabilityStatus.TOOL_MISSING
                                if not bios_resp.available
                                else AvailabilityStatus.UNAVAILABLE
                            )
                        ),
                        permission=(
                            PermissionStatus.DENIED
                            if bios_resp.permission_denied
                            else PermissionStatus.NOT_APPLICABLE
                        ),
                        confidence=ConfidenceLevel.UNVERIFIED,
                        notes="BIOS DMI attributes unavailable without elevated privileges.",
                    )
                )

        return MotherboardBIOSInfo(
            manufacturer=board_vendor,
            product=board_name,
            version=board_version,
            system_vendor=sys_vendor,
            system_product=product_name,
            bios_vendor=bios_vendor,
            bios_version=bios_version,
            bios_release_date=bios_date,
            evidence=evidence,
        )
