"""Parsers for `/etc/os-release` and `/proc/uptime`."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ParsedOSRelease:
    """Linux distribution identification parsed from `/etc/os-release`."""

    name: str | None = None
    version: str | None = None
    pretty_name: str | None = None


def parse_os_release(raw: str) -> ParsedOSRelease:
    """Parse KEY=VALUE pairs from `/etc/os-release`."""
    values: dict[str, str] = {}
    for line in raw.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, val = stripped.split("=", 1)
        cleaned = val.strip().strip('"').strip("'")
        values[key.strip().upper()] = cleaned

    return ParsedOSRelease(
        name=values.get("NAME") or None,
        version=values.get("VERSION_ID") or values.get("VERSION") or None,
        pretty_name=values.get("PRETTY_NAME") or None,
    )


def parse_proc_uptime(raw: str) -> float | None:
    """Parse system uptime in seconds from `/proc/uptime`."""
    parts = raw.strip().split()
    if not parts:
        return None
    try:
        uptime = float(parts[0])
        return round(uptime, 1) if uptime >= 0 else None
    except ValueError:
        return None
