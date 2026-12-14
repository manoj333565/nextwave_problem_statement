"""Typed domain exceptions for HardwareGPT."""

from __future__ import annotations

from typing import Any


class HardwareGPTError(Exception):
    """Base exception for all HardwareGPT domain errors."""

    default_code: str = "HARDWAREGPT_ERROR"

    def __init__(
        self,
        message: str,
        *,
        code: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.code = code or self.default_code
        self.details: dict[str, Any] = details or {}

    def __str__(self) -> str:
        return f"[{self.code}] {self.message}"


class SecurityViolationError(HardwareGPTError):
    """Raised when an operation violates allow-list, path, or argument safety policies."""

    default_code = "SECURITY_VIOLATION"


class ToolUnavailableError(HardwareGPTError):
    """Raised when a requested system inspection utility is not installed or unsupported."""

    default_code = "TOOL_UNAVAILABLE"


class PermissionDeniedError(HardwareGPTError):
    """Raised when inspection fails due to insufficient OS permissions."""

    default_code = "PERMISSION_DENIED"


class CommandTimeoutError(HardwareGPTError):
    """Raised when an allow-listed inspection command exceeds its timeout."""

    default_code = "COMMAND_TIMEOUT"


class ParseError(HardwareGPTError):
    """Raised when raw hardware output cannot be parsed into expected structure."""

    default_code = "PARSE_ERROR"


class LLMProviderError(HardwareGPTError):
    """Raised when an LLM backend fails authentication, connectivity, or response parsing."""

    default_code = "LLM_PROVIDER_ERROR"


class ConfigurationError(HardwareGPTError):
    """Raised when application settings are invalid or incomplete."""

    default_code = "CONFIGURATION_ERROR"
