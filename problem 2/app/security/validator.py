"""Input, argument, binary, and path validators enforcing allow-list security."""

from __future__ import annotations

import os
import re
from pathlib import Path, PurePosixPath
from typing import Any

from app.core.errors import SecurityViolationError
from app.security.policy import (
    ALLOWED_BIN_DIRS,
    ALLOWED_COMMANDS,
    FORBIDDEN_BINARIES,
    AllowedCommandSpec,
)

_SHELL_META_RE = re.compile(r"[;&|`$><\r\n\x00\\]")
_TOOL_ID_RE = re.compile(r"^[a-z0-9_]+$")
_SYSFS_REL_RE = re.compile(r"^[a-zA-Z0-9._/-]+$")
_ALLOWED_DOMAIN_ARG_KEYS = frozenset({"refresh"})


def validate_tool_id(tool_id: str) -> AllowedCommandSpec:
    """Validate that `tool_id` resolves strictly to an allow-listed command spec."""
    if not isinstance(tool_id, str) or not tool_id:
        raise SecurityViolationError("Tool ID must be a non-empty string")

    if _SHELL_META_RE.search(tool_id) or not _TOOL_ID_RE.match(tool_id):
        raise SecurityViolationError(
            "Rejected unsafe or malformed tool ID",
            details={"tool_id": tool_id[:64]},
        )

    if tool_id in FORBIDDEN_BINARIES:
        raise SecurityViolationError(
            "Forbidden binary requested",
            details={"tool_id": tool_id},
        )

    spec = ALLOWED_COMMANDS.get(tool_id)
    if spec is None:
        raise SecurityViolationError(
            "Command is not on the hardware inspection allow-list",
            details={"tool_id": tool_id},
        )
    if spec.binary in FORBIDDEN_BINARIES:
        raise SecurityViolationError(
            "Policy misconfiguration: forbidden binary in allow-list",
            details={"binary": spec.binary},
        )
    return spec


def validate_domain_tool_arguments(
    tool_name: str,
    arguments: dict[str, Any] | None,
) -> dict[str, bool]:
    """Validate arguments supplied by an LLM or caller for a domain inspection tool."""
    if arguments is None:
        return {"refresh": False}
    if not isinstance(arguments, dict):
        raise SecurityViolationError(
            "Tool arguments must be a dictionary",
            details={"tool_name": tool_name},
        )

    unexpected = set(arguments.keys()) - _ALLOWED_DOMAIN_ARG_KEYS
    if unexpected:
        raise SecurityViolationError(
            "Unsupported or disallowed tool arguments",
            details={"tool_name": tool_name, "unexpected_keys": sorted(unexpected)},
        )

    refresh_val = arguments.get("refresh", False)
    if not isinstance(refresh_val, bool):
        raise SecurityViolationError(
            "Invalid 'refresh' argument type; expected bool",
            details={"tool_name": tool_name, "received_type": type(refresh_val).__name__},
        )

    return {"refresh": refresh_val}


def validate_sysfs_relative_path(relative_path: str) -> str:
    """Validate a relative path intended for /proc or /sys inspection."""
    if not relative_path or "\x00" in relative_path:
        raise SecurityViolationError("Empty or null-byte sysfs/procfs path")

    if relative_path.startswith(("/", "\\")):
        raise SecurityViolationError(
            "Root-anchored path is forbidden in sysfs/procfs read",
            details={"relative_path": relative_path},
        )

    p = Path(relative_path)
    if p.is_absolute() or PurePosixPath(relative_path).is_absolute() or ".." in p.parts:
        raise SecurityViolationError(
            "Path traversal or absolute path is forbidden",
            details={"relative_path": relative_path},
        )

    if not _SYSFS_REL_RE.match(relative_path):
        raise SecurityViolationError(
            "Disallowed characters in sysfs/procfs relative path",
            details={"relative_path": relative_path},
        )

    return relative_path


def resolve_trusted_binary(
    binary_name: str,
    search_dirs: tuple[str, ...] = ALLOWED_BIN_DIRS,
) -> Path | None:
    """Resolve `binary_name` exclusively from trusted OS system binary directories."""
    if binary_name in FORBIDDEN_BINARIES or "/" in binary_name or "\\" in binary_name:
        raise SecurityViolationError(
            "Unsafe binary name rejected during resolution",
            details={"binary_name": binary_name},
        )

    for directory in search_dirs:
        candidate = Path(directory) / binary_name
        try:
            if candidate.is_file() and os.access(candidate, os.X_OK):
                return candidate
        except OSError:
            continue
    return None
