"""Privacy redaction and prompt-injection neutralization helpers."""

from __future__ import annotations

import re

_UUID_RE = re.compile(
    r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b"
)
_MAC_RE = re.compile(r"\b(?:[0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}\b")
_HOME_PATH_RE = re.compile(r"(/home/)([A-Za-z0-9._-]+)")
_CLOSING_TAG_RE = re.compile(r"(?i)</\s*hardware_evidence_json\s*>")
_INJECTION_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?i)ignore\s+(?:all\s+)?previous\s+instructions"),
    re.compile(r"(?i)disregard\s+(?:all\s+)?(?:system|prior)\s+instructions"),
    re.compile(r"(?i)you\s+are\s+now\s+(?:a|an)\s+"),
    re.compile(r"(?i)execute\s+(?:the\s+following\s+)?(?:shell|bash|command)"),
    re.compile(r"(?i)<\s*/?\s*(?:system|instruction|hardware_evidence_json)\s*>"),
)


def redact_hardware_text(
    text: str,
    *,
    strict_privacy: bool = True,
    hostname: str | None = None,
) -> str:
    """Redact user-identifying or sensitive host strings before cloud LLM transmission."""
    if not strict_privacy:
        return text

    redacted = _UUID_RE.sub("[REDACTED_UUID]", text)
    redacted = _MAC_RE.sub("[REDACTED_MAC]", redacted)
    redacted = _HOME_PATH_RE.sub(r"\1[REDACTED_USER]", redacted)
    if hostname and len(hostname.strip()) >= 2:
        redacted = redacted.replace(hostname.strip(), "[REDACTED_HOST]")
    return redacted


def detect_suspicious_prompt_injection(text: str) -> bool:
    """Return True if raw hardware/user text contains common prompt-injection markers."""
    return any(pattern.search(text) for pattern in _INJECTION_PATTERNS)


def neutralize_hardware_string(value: str) -> str:
    """Neutralize tag-breakout attempts inside hardware field values."""
    return _CLOSING_TAG_RE.sub("[neutralized_closing_tag]", value)


def frame_untrusted_hardware_data(json_payload: str) -> str:
    """Wrap serialized hardware JSON inside strict untrusted-data boundaries."""
    safe_payload = neutralize_hardware_string(json_payload)
    return f"<hardware_evidence_json>\n{safe_payload}\n</hardware_evidence_json>"
