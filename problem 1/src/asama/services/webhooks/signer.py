"""HMAC-SHA256 webhook payload signing and verification."""

from __future__ import annotations

import hashlib
import hmac
import time


def build_canonical_string(timestamp: int, delivery_id: str, body: bytes) -> bytes:
    """Build canonical signed payload: '{timestamp}.{delivery_id}.{raw_body}'."""
    prefix = f"{timestamp}.{delivery_id}.".encode()
    return prefix + body


def sign_webhook_payload(
    secret: str,
    timestamp: int,
    delivery_id: str,
    body: bytes,
    *,
    prev_secret: str | None = None,
) -> str:
    """Create X-Asama-Signature header ('t=<ts>,v1=<hex>[,v1_prev=<hex>]')."""
    message = build_canonical_string(timestamp, delivery_id, body)
    sig = hmac.new(secret.encode("utf-8"), message, hashlib.sha256).hexdigest()
    header = f"t={timestamp},v1={sig}"
    if prev_secret:
        prev_sig = hmac.new(prev_secret.encode("utf-8"), message, hashlib.sha256).hexdigest()
        header = f"{header},v1_prev={prev_sig}"
    return header


def parse_signature_header(header_value: str) -> tuple[int, list[str]]:
    """Parse 't=<ts>,v1=<sig>[,v1_prev=<sig>]' into (timestamp, signatures)."""
    timestamp: int | None = None
    sigs: list[str] = []
    for part in header_value.split(","):
        if "=" not in part:
            continue
        k, v = part.strip().split("=", 1)
        if k == "t":
            timestamp = int(v)
        elif k in ("v1", "v1_prev"):
            sigs.append(v)
    if timestamp is None or not sigs:
        raise ValueError("Malformed X-Asama-Signature header")
    return timestamp, sigs


def verify_webhook_signature(
    secret: str,
    delivery_id: str,
    signature_header: str,
    body: bytes,
    *,
    max_age_seconds: int = 300,
    now: int | None = None,
) -> bool:
    """Verify HMAC-SHA256 signature and timestamp replay window."""
    try:
        ts, sigs = parse_signature_header(signature_header)
    except ValueError:
        return False

    current_ts = int(time.time()) if now is None else now
    if abs(current_ts - ts) > max_age_seconds:
        return False

    expected = hmac.new(
        secret.encode("utf-8"),
        build_canonical_string(ts, delivery_id, body),
        hashlib.sha256,
    ).hexdigest()

    return any(hmac.compare_digest(expected, candidate) for candidate in sigs)
