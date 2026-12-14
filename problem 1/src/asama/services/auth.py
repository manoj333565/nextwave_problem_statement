"""Authentication, API key hashing, and webhook secret encryption helpers."""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
from functools import lru_cache

from cryptography.fernet import Fernet

from asama.config import get_settings


def hash_api_key(raw_key: str, pepper: str | None = None) -> str:
    """Compute server-peppered HMAC-SHA256 hash of a high-entropy API key."""
    key_pepper = (pepper if pepper is not None else get_settings().api_key_pepper).encode("utf-8")
    return hmac.new(key_pepper, raw_key.encode("utf-8"), hashlib.sha256).hexdigest()


def generate_api_key() -> tuple[str, str, str]:
    """Generate a new API key and return (raw_key, prefix, hash)."""
    prefix = f"asama_{secrets.token_hex(4)}"
    secret_part = secrets.token_hex(20)
    raw_key = f"{prefix}_{secret_part}"
    return raw_key, prefix, hash_api_key(raw_key)


def extract_api_key_prefix(raw_key: str) -> str | None:
    """Extract lookup prefix from 'asama_<8hex>_<40hex>'."""
    parts = raw_key.split("_", 2)
    if len(parts) != 3 or parts[0] != "asama":
        return None
    return f"{parts[0]}_{parts[1]}"


def verify_api_key(raw_key: str, stored_hash: str) -> bool:
    """Verify an incoming API key using constant-time comparison."""
    computed = hash_api_key(raw_key)
    return hmac.compare_digest(computed, stored_hash)


def generate_webhook_secret() -> str:
    """Generate a random 256-bit hex webhook secret."""
    return secrets.token_hex(32)


@lru_cache
def _get_fernet(raw_key: str) -> Fernet:
    """Build a Fernet instance from a configured base64 key or fallback passphrase."""
    try:
        return Fernet(raw_key.encode("ascii"))
    except Exception:
        digest = hashlib.sha256(raw_key.encode("utf-8")).digest()
        return Fernet(base64.urlsafe_b64encode(digest))


def encrypt_secret(plaintext: str) -> str:
    """Encrypt a webhook secret for at-rest database storage."""
    fernet = _get_fernet(get_settings().secret_encryption_key)
    return fernet.encrypt(plaintext.encode("utf-8")).decode("ascii")


def decrypt_secret(ciphertext: str) -> str:
    """Decrypt a stored webhook secret."""
    fernet = _get_fernet(get_settings().secret_encryption_key)
    return fernet.decrypt(ciphertext.encode("ascii")).decode("utf-8")
