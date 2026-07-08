"""Unit tests for security helpers (no DB)."""
from __future__ import annotations

from app.core.security import generate_api_key, hash_api_key


def test_generate_api_key_format():
    raw, hsh, prefix = generate_api_key()
    assert raw.startswith("tp_")
    assert len(raw) > 24
    assert prefix == raw[:8]
    # sha256 hex is 64 chars
    assert isinstance(hsh, str)
    assert len(hsh) == 64


def test_hash_is_deterministic():
    raw, _, _ = generate_api_key()
    assert hash_api_key(raw) == hash_api_key(raw)


def test_unique_keys():
    _, _, _ = generate_api_key()
    keys = {generate_api_key()[0] for _ in range(50)}
    assert len(keys) == 50
