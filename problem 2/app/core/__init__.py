"""Core cross-cutting utilities: configuration, typed errors, and sanitized logging."""

from app.core.config import LLMProviderType, PrivacyMode, Settings, get_settings
from app.core.errors import (
    CommandTimeoutError,
    ConfigurationError,
    HardwareGPTError,
    LLMProviderError,
    ParseError,
    PermissionDeniedError,
    SecurityViolationError,
    ToolUnavailableError,
)
from app.core.logging import SanitizingFilter, configure_logging, get_logger, sanitize_log_text

__all__ = [
    "CommandTimeoutError",
    "ConfigurationError",
    "HardwareGPTError",
    "LLMProviderError",
    "LLMProviderType",
    "ParseError",
    "PermissionDeniedError",
    "PrivacyMode",
    "SanitizingFilter",
    "SecurityViolationError",
    "Settings",
    "ToolUnavailableError",
    "configure_logging",
    "get_logger",
    "get_settings",
    "sanitize_log_text",
]
