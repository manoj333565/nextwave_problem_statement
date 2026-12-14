"""Unit tests for Milestone 1 core configuration, errors, and sanitized logging."""

from __future__ import annotations

import json
import logging
from io import StringIO

import pytest
from pydantic import SecretStr, ValidationError

from app.core.config import Settings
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
from app.core.logging import (
    JsonLogFormatter,
    SanitizingFilter,
    configure_logging,
    sanitize_log_text,
)


@pytest.mark.unit
def test_settings_defaults_and_key_validation() -> None:
    settings = Settings(_env_file=None)
    assert settings.llm_provider == "gemini"
    assert settings.privacy_mode == "strict"
    assert settings.command_timeout_sec == 5.0
    assert settings.max_output_bytes == 262_144
    assert settings.has_valid_gemini_key() is False

    placeholder = Settings(_env_file=None, gemini_api_key=SecretStr("your_gemini_api_key_here"))
    assert placeholder.has_valid_gemini_key() is False

    configured = Settings(_env_file=None, gemini_api_key=SecretStr("test-key-1234567890"))
    assert configured.has_valid_gemini_key() is True


@pytest.mark.unit
def test_settings_env_overrides_and_bounds(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HARDWAREGPT_LLM_PROVIDER", "ollama")
    monkeypatch.setenv("HARDWAREGPT_PRIVACY_MODE", "standard")
    monkeypatch.setenv("HARDWAREGPT_LOG_LEVEL", "debug")
    monkeypatch.setenv("HARDWAREGPT_COMMAND_TIMEOUT_SEC", "8.5")

    settings = Settings(_env_file=None)
    assert settings.llm_provider == "ollama"
    assert settings.privacy_mode == "standard"
    assert settings.log_level == "DEBUG"
    assert settings.command_timeout_sec == 8.5

    with pytest.raises(ValidationError):
        Settings(_env_file=None, command_timeout_sec=30.0)


@pytest.mark.unit
def test_error_hierarchy_and_formatting() -> None:
    err = PermissionDeniedError("cannot read /dev/mem", details={"tool": "dmidecode"})
    assert isinstance(err, HardwareGPTError)
    assert err.code == "PERMISSION_DENIED"
    assert err.details == {"tool": "dmidecode"}
    assert str(err) == "[PERMISSION_DENIED] cannot read /dev/mem"

    for cls, expected_code in [
        (SecurityViolationError, "SECURITY_VIOLATION"),
        (ToolUnavailableError, "TOOL_UNAVAILABLE"),
        (CommandTimeoutError, "COMMAND_TIMEOUT"),
        (ParseError, "PARSE_ERROR"),
        (LLMProviderError, "LLM_PROVIDER_ERROR"),
        (ConfigurationError, "CONFIGURATION_ERROR"),
    ]:
        instance = cls("boom")
        assert isinstance(instance, HardwareGPTError)
        assert instance.code == expected_code


@pytest.mark.unit
def test_sanitize_log_text_redacts_secrets_and_pii() -> None:
    raw = (
        "Calling provider with api_key=supersecret123 Bearer tok_abc999 "
        "AIzaSyDummyKeyValue123456789012345 "
        "mount=/home/alice/projects uuid=123e4567-e89b-12d3-a456-426614174000"
    )
    sanitized = sanitize_log_text(raw, secrets=["supersecret123"], strict_privacy=True)
    assert "supersecret123" not in sanitized
    assert "tok_abc999" not in sanitized
    assert "AIzaSyDummyKeyValue" not in sanitized
    assert "alice" not in sanitized
    assert "123e4567-e89b-12d3-a456-426614174000" not in sanitized
    assert "/home/[REDACTED_USER]" in sanitized
    assert "[REDACTED_UUID]" in sanitized


@pytest.mark.unit
def test_logging_filter_and_json_formatter() -> None:
    settings = Settings(
        _env_file=None,
        gemini_api_key=SecretStr("secret-gemini-value-999"),
        log_json=True,
        log_level="INFO",
    )
    logger = configure_logging(settings)
    assert len(logger.handlers) == 1

    stream = StringIO()
    handler = logging.StreamHandler(stream)
    handler.addFilter(SanitizingFilter(secrets=["secret-gemini-value-999"], strict_privacy=True))
    handler.setFormatter(JsonLogFormatter())

    test_logger = logging.getLogger("hardwaregpt.test_stream")
    test_logger.propagate = False
    test_logger.handlers = [handler]
    test_logger.setLevel(logging.INFO)
    test_logger.info("Using key %s on /home/bob", "secret-gemini-value-999")

    parsed = json.loads(stream.getvalue().strip())
    assert parsed["level"] == "INFO"
    assert "secret-gemini-value-999" not in parsed["message"]
    assert "bob" not in parsed["message"]
    assert "[REDACTED_SECRET]" in parsed["message"]
    assert "/home/[REDACTED_USER]" in parsed["message"]
