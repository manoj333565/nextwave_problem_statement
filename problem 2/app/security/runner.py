"""Safe allow-listed subprocess runner enforcing shell=False, timeouts, and byte caps."""

from __future__ import annotations

import subprocess
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from app.core.errors import SecurityViolationError
from app.core.logging import get_logger
from app.schemas.common import CommandResponse
from app.security.policy import (
    ALLOWED_BIN_DIRS,
    DEFAULT_MAX_OUTPUT_BYTES,
    DEFAULT_TIMEOUT_SEC,
    MAX_TIMEOUT_SEC,
    SANDBOX_ENV,
)
from app.security.validator import resolve_trusted_binary, validate_tool_id

_logger = get_logger("security.runner")

_PERMISSION_MARKERS = (
    "permission denied",
    "operation not permitted",
    "/dev/mem",
    "eacces",
    "eperm",
    "are you root",
)

SubprocessRunnerFn = Callable[..., subprocess.CompletedProcess[bytes]]
BinaryResolverFn = Callable[[str, tuple[str, ...]], Path | None]


def _truncate_bytes(raw: bytes | None, max_bytes: int) -> tuple[str, bool]:
    if not raw:
        return "", False
    if len(raw) <= max_bytes:
        return raw.decode("utf-8", errors="replace"), False
    sliced = raw[:max_bytes]
    return sliced.decode("utf-8", errors="replace"), True


def _is_permission_error(exit_code: int, stderr_text: str) -> bool:
    if exit_code == 0:
        return False
    low = stderr_text.lower()
    return any(marker in low for marker in _PERMISSION_MARKERS)


class SafeCommandRunner:
    """Executes strictly allow-listed read-only Linux inspection commands safely."""

    def __init__(
        self,
        *,
        timeout_sec: float = DEFAULT_TIMEOUT_SEC,
        max_output_bytes: int = DEFAULT_MAX_OUTPUT_BYTES,
        search_dirs: tuple[str, ...] = ALLOWED_BIN_DIRS,
        binary_resolver: BinaryResolverFn = resolve_trusted_binary,
        subprocess_runner: SubprocessRunnerFn | None = None,
    ) -> None:
        if timeout_sec <= 0 or timeout_sec > MAX_TIMEOUT_SEC:
            raise SecurityViolationError(
                f"Timeout must be between 0 and {MAX_TIMEOUT_SEC} seconds",
                details={"timeout_sec": timeout_sec},
            )
        if max_output_bytes < 1024:
            raise SecurityViolationError(
                "max_output_bytes must be at least 1024 bytes",
                details={"max_output_bytes": max_output_bytes},
            )

        self._timeout_sec = timeout_sec
        self._max_output_bytes = max_output_bytes
        self._search_dirs = search_dirs
        self._binary_resolver = binary_resolver
        self._subprocess_runner: SubprocessRunnerFn = subprocess_runner or self._default_run

    @staticmethod
    def _default_run(argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[bytes]:
        # shell=False and validated allow-listed argv are enforced by SafeCommandRunner.
        return subprocess.run(argv, **kwargs)  # noqa: S603

    def execute(self, tool_id: str) -> CommandResponse:
        """Validate `tool_id`, resolve trusted binary, and execute with strict limits."""
        spec = validate_tool_id(tool_id)
        bin_path = self._binary_resolver(spec.binary, self._search_dirs)
        if bin_path is None:
            _logger.info("tool_audit tool_id=%s status=tool_missing", tool_id)
            return CommandResponse(
                tool_id=tool_id,
                exit_code=127,
                available=False,
                stderr=f"{spec.binary}: command not found in trusted system directories",
            )

        argv = [str(bin_path), *spec.fixed_args]
        started = time.perf_counter()

        try:
            completed = self._subprocess_runner(
                argv,
                shell=False,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=False,
                timeout=self._timeout_sec,
                env=SANDBOX_ENV,
            )
        except subprocess.TimeoutExpired as exc:
            duration_ms = round((time.perf_counter() - started) * 1000.0, 2)
            raw_out = exc.stdout if isinstance(exc.stdout, bytes) else b""
            stdout_text, out_trunc = _truncate_bytes(raw_out, self._max_output_bytes)
            _logger.warning(
                "tool_audit tool_id=%s status=timeout duration_ms=%.2f",
                tool_id,
                duration_ms,
            )
            return CommandResponse(
                tool_id=tool_id,
                stdout=stdout_text,
                stderr=f"Command timed out after {self._timeout_sec}s",
                exit_code=124,
                timed_out=True,
                truncated=out_trunc,
            )
        except PermissionError as exc:
            _logger.info("tool_audit tool_id=%s status=permission_denied", tool_id)
            return CommandResponse(
                tool_id=tool_id,
                exit_code=126,
                permission_denied=True,
                stderr=str(exc),
            )
        except FileNotFoundError as exc:
            _logger.info("tool_audit tool_id=%s status=tool_missing", tool_id)
            return CommandResponse(
                tool_id=tool_id,
                exit_code=127,
                available=False,
                stderr=str(exc),
            )

        duration_ms = round((time.perf_counter() - started) * 1000.0, 2)
        stdout_text, out_trunc = _truncate_bytes(completed.stdout, self._max_output_bytes)
        stderr_text, err_trunc = _truncate_bytes(completed.stderr, self._max_output_bytes)
        truncated = out_trunc or err_trunc
        perm_denied = _is_permission_error(completed.returncode, stderr_text)

        _logger.info(
            "tool_audit tool_id=%s exit_code=%d duration_ms=%.2f bytes=%d "
            "truncated=%s permission_denied=%s",
            tool_id,
            completed.returncode,
            duration_ms,
            len(completed.stdout or b""),
            truncated,
            perm_denied,
        )

        return CommandResponse(
            tool_id=tool_id,
            stdout=stdout_text,
            stderr=stderr_text,
            exit_code=completed.returncode,
            available=True,
            permission_denied=perm_denied,
            timed_out=False,
            truncated=truncated,
        )
