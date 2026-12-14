"""Parsers for `dmidecode -t baseboard` and `dmidecode -t bios`."""

from __future__ import annotations

from dataclasses import dataclass

_PLACEHOLDER_VALUES = frozenset(
    {
        "",
        "not specified",
        "to be filled by o.e.m.",
        "default string",
        "unknown",
        "none",
    }
)


@dataclass(frozen=True)
class ParsedBaseboard:
    """Motherboard fields parsed from `dmidecode -t baseboard`."""

    manufacturer: str | None = None
    product: str | None = None
    version: str | None = None


@dataclass(frozen=True)
class ParsedBIOS:
    """BIOS/UEFI fields parsed from `dmidecode -t bios`."""

    vendor: str | None = None
    version: str | None = None
    release_date: str | None = None


def _clean(value: str | None) -> str | None:
    if value is None:
        return None
    stripped = value.strip()
    if stripped.lower() in _PLACEHOLDER_VALUES:
        return None
    return stripped


def _extract_kv(raw: str, section_header: str) -> dict[str, str]:
    in_section = False
    kv: dict[str, str] = {}
    for line in raw.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if stripped == section_header:
            in_section = True
            continue
        if in_section and ":" in stripped:
            k, v = stripped.split(":", 1)
            kv[k.strip()] = v.strip()
    return kv


def parse_dmidecode_baseboard(raw: str) -> ParsedBaseboard:
    """Parse `dmidecode -t baseboard` output."""
    kv = _extract_kv(raw, "Base Board Information")
    return ParsedBaseboard(
        manufacturer=_clean(kv.get("Manufacturer")),
        product=_clean(kv.get("Product Name")),
        version=_clean(kv.get("Version")),
    )


def parse_dmidecode_bios(raw: str) -> ParsedBIOS:
    """Parse `dmidecode -t bios` output."""
    kv = _extract_kv(raw, "BIOS Information")
    return ParsedBIOS(
        vendor=_clean(kv.get("Vendor")),
        version=_clean(kv.get("Version")),
        release_date=_clean(kv.get("Release Date")),
    )
