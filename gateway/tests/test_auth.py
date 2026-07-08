"""Integration tests: API-key auth dependency.

Skipped automatically when Postgres isn't reachable.
"""
from __future__ import annotations

import pytest

from app.db.models import APIKey
from tests.conftest import needs_postgres

pytestmark = [needs_postgres, pytest.mark.asyncio]


async def _seed_key(db_session, raw_key: str, hsh: str, prefix: str) -> APIKey:
    row = APIKey(
        key_hash=hsh,
        key_prefix=prefix,
        name="test-key",
        is_active=True,
    )
    db_session.add(row)
    await db_session.commit()
    return row


async def test_missing_authorization_returns_401(client):
    r = await client.post(
        "/v1/chat/completions",
        json={"model": "gpt-4o-mini", "messages": [{"role": "user", "content": "hi"}]},
    )
    assert r.status_code == 401
    assert "API key" in r.json()["detail"]


async def test_invalid_key_returns_401(client):
    r = await client.post(
        "/v1/chat/completions",
        json={"model": "gpt-4o-mini", "messages": [{"role": "user", "content": "hi"}]},
        headers={"Authorization": "Bearer tp_bogus"},
    )
    assert r.status_code == 401


async def test_valid_key_passes_auth_list_models(client, db_session, new_api_key):
    raw, hsh, prefix = new_api_key
    await _seed_key(db_session, raw, hsh, prefix)
    r = await client.get(
        "/v1/models",
        headers={"Authorization": f"Bearer {raw}"},
    )
    assert r.status_code == 200


async def test_x_tokenpilot_key_header_also_works(client, db_session, new_api_key):
    raw, hsh, prefix = new_api_key
    await _seed_key(db_session, raw, hsh, prefix)
    r = await client.get(
        "/v1/models",
        headers={"x-tokenpilot-key": raw},
    )
    assert r.status_code == 200


async def test_inactive_key_rejected(client, db_session, new_api_key):
    raw, hsh, prefix = new_api_key
    row = APIKey(key_hash=hsh, key_prefix=prefix, name="inactive", is_active=False)
    db_session.add(row)
    await db_session.commit()
    r = await client.get("/v1/models", headers={"Authorization": f"Bearer {raw}"})
    assert r.status_code == 401
