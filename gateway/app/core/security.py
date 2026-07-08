"""API key generation and hashing.

The raw key is shown to the user once on creation and never persisted.
The database stores only the sha256 hex digest and an 8-char prefix for display.
"""
from __future__ import annotations

import hashlib
import secrets

_PREFIX_LEN = 8
_KEY_PREFIX = "tp"


def generate_api_key() -> tuple[str, str, str]:
    """Create a new API key.

    Returns
    -------
    raw_key:
        Token to share with the client (shown once).
    key_hash:
        sha256 hex digest of ``raw_key`` (stored in DB).
    key_prefix:
        First 8 characters of ``raw_key`` for display / lookup.
    """
    body = secrets.token_urlsafe(32)
    raw_key = f"{_KEY_PREFIX}_{body}"
    return raw_key, _sha256_hex(raw_key), raw_key[:_PREFIX_LEN]


def hash_api_key(raw_key: str) -> str:
    """Compute the deterministic storage representation of an API key."""
    return _sha256_hex(raw_key)


def _sha256_hex(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()
