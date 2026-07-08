"""Integration tests for /v1/embeddings."""
from __future__ import annotations

import litellm
import pytest
from sqlalchemy import select

from app.db.models import APIKey, Request
from tests.conftest import make_embedding_response, needs_postgres

pytestmark = [needs_postgres, pytest.mark.asyncio]


async def _seed_key(db_session, raw: str, hsh: str, prefix: str) -> None:
    db_session.add(
        APIKey(key_hash=hsh, key_prefix=prefix, name="test-key", is_active=True)
    )
    await db_session.commit()


async def test_embeddings_returns_openai_shape(
    client, db_session, new_api_key, monkeypatch
):
    raw, hsh, prefix = new_api_key
    await _seed_key(db_session, raw, hsh, prefix)

    async def fake_aembedding(*, model, input, **kwargs):
        return make_embedding_response(
            embeddings=[[0.1, 0.2, 0.3], [0.4, 0.5, 0.6]],
            prompt_tokens=4,
        )

    monkeypatch.setattr(litellm, "aembedding", fake_aembedding)

    r = await client.post(
        "/v1/embeddings",
        json={"model": "text-embedding-3-small", "input": ["hello", "world"]},
        headers={"Authorization": f"Bearer {raw}"},
    )
    assert r.status_code == 200
    body = r.json()
    assert body["object"] == "list"
    assert len(body["data"]) == 2
    assert body["data"][0]["embedding"] == [0.1, 0.2, 0.3]
    assert body["usage"]["prompt_tokens"] == 4

    rows = (await db_session.execute(select(Request))).scalars().all()
    assert len(rows) == 1
    row = rows[0]
    assert row.endpoint == "embeddings"
    assert row.status == "success"
    assert row.input_tokens == 4
