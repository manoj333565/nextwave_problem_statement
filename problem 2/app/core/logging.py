"""Structured logging setup with secret and privacy sanitization."""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Any

from app.core.config import Settings

_API_KEY_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"AIza[0-9A-Za-z_-]{20,}"),
    re.compile(r"(?i)(Bearer\s+)[A-Za-z0-9._-]+"),
    re.compile(r"(?i)((?:api[_-]?key|token|secret)\s*[:=]\s*)([^\s,;\"']+)"),
)
_UUID_PATTERN = re.compile(
    r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b"
)
_HOME_PATH_PATTERN = re.compile(r"(/home/)([A-Za-z0-9._-]+)")


def sanitize_log_text(
    text: str,
    *,
    secrets: Iterable[str] = (),
    strict_privacy: bool = True,
) -> str:
    """Redact API keys, tokens, and optional PII identifiers from log strings."""
    cleaned = text
    for secret in secrets:
        if secret and len(secret) >= 4:
            cleaned = cleaned.replace(secret, "[REDACTED_SECRET]")

    cleaned = _API_KEY_PATTERNS[0].sub("[REDACTED_API_KEY]", cleaned)
    cleaned = _API_KEY_PATTERNS[1].sub(r"\1[REDACTED_TOKEN]", cleaned)
    cleaned = _API_KEY_PATTERNS[2].sub(r"\1[REDACTED]", cleaned)

    if strict_privacy:
        cleaned = _UUID_PATTERN.sub("[REDACTED_UUID]", cleaned)
        cleaned = _HOME_PATH_PATTERN.sub(r"\1[REDACTED_USER]", cleaned)

    return cleaned


class SanitizingFilter(logging.Filter):
    """Logging filter that strips secrets and sensitive identifiers from records."""

    def __init__(
        self,
        *,
        secrets: Iterable[str] = (),
        strict_privacy: bool = True,
    ) -> None:
        super().__init__()
        self._secrets = tuple(s for s in secrets if s and len(s) >= 4)
        self._strict_privacy = strict_privacy

    def filter(self, record: logging.LogRecord) -> bool:
        rendered = record.getMessage()
        sanitized = sanitize_log_text(
            rendered,
            secrets=self._secrets,
            strict_privacy=self._strict_privacy,
        )
        if sanitized != rendered:
            record.msg = sanitized
            record.args = ()
        return True


class JsonLogFormatter(logging.Formatter):
    """Emit structured single-line JSON log entries."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.now(UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=True)


def configure_logging(settings: Settings) -> logging.Logger:
    """Configure and return the root HardwareGPT application logger."""
    logger = logging.getLogger("hardwaregpt")
    logger.setLevel(getattr(logging, settings.log_level, logging.INFO))
    logger.propagate = False

    # Replace existing handlers so repeated configuration remains idempotent.
    for existing in list(logger.handlers):
        logger.removeHandler(existing)

    secrets: list[str] = []
    if settings.gemini_api_key is not None:
        raw_secret = settings.gemini_api_key.get_secret_value().strip()
        if raw_secret:
            secrets.append(raw_secret)

    handler = logging.StreamHandler()
    handler.addFilter(
        SanitizingFilter(
            secrets=secrets,
            strict_privacy=settings.privacy_mode == "strict",
        )
    )
    if settings.log_json:
        handler.setFormatter(JsonLogFormatter())
    else:
        handler.setFormatter(
            logging.Formatter("%(asctime)s | %(levelname)s | %(name)s | %(message)s")
        )

    logger.addHandler(handler)
    return logger


def get_logger(name: str) -> logging.Logger:
    """Return a child logger under the hardwaregpt namespace."""
    if name.startswith("hardwaregpt"):
        return logging.getLogger(name)
    return logging.getLogger(f"hardwaregpt.{name}")
