"""Integration tests for streaming /v1/chat/completions."""
from __future__ import annotations

import asyncio

import litellm
import pytest
from sqlalchemy import select

from app.db.models import APIKey, Request
from tests.conftest import (
    aiter_chunks,
    make_chunk,
    needs_postgres,
)

pytestmark = [needs_postgres, pytest.mark.asyncio]


async def _seed_key(db_session, raw: str, hsh: str, prefix: str) -> None:
    db_session.add(
        APIKey(key_hash=hsh, key_prefix=prefix, name="test-key", is_active=True)
    )
    await db_session.commit()


async def test_streaming_emits_valid_sse(client, db_session, new_api_key, monkeypatch):
    raw, hsh, prefix = new_api_key
    await _seed_key(db_session, raw, hsh, prefix)

    chunks = [
        make_chunk(role="assistant", content="He"),
        make_chunk(content="llo "),
        make_chunk(content="world", finish_reason="stop"),
    ]

    async def fake_acompletion(*, model, messages=None, stream=False, **kwargs):
        if not stream:
            raise AssertionError("stream must be True")
        return aiter_chunks(chunks)

    monkeypatch.setattr(litellm, "acompletion", fake_acompletion)

    async with client.stream(
        "POST",
        "/v1/chat/completions",
        json={
            "model": "gpt-4o-mini",
            "stream": True,
            "messages": [{"role": "user", "content": "hi"}],
        },
        headers={"Authorization": f"Bearer {raw}"},
    ) as r:
        assert r.status_code == 200
        assert r.headers["content-type"].startswith("text/event-stream")
        body = b""
        async for chunk in r.aiter_bytes():
            body += chunk

    text = body.decode()
    parts = [p for p in text.split("\n\n") if p.startswith("data: ")]
    assert parts[-1] == "data: [DONE]"
    assert '"role":"assistant"' in parts[0]

    import json
    pieces = []
    for line in parts[:-1]:
        pieces.append(json.loads(line[len("data: ") :])["choices"][0]["delta"].get("content", ""))
    assert "".join(pieces).strip() == "Hello world"

    # Wait for the BackgroundTask to flush.
    for _ in range(20):
        await asyncio.sleep(0.05)
        rows = (await db_session.execute(select(Request))).scalars().all()
        if rows and rows[0].status in ("success", "error"):
            break
    rows = (await db_session.execute(select(Request))).scalars().all()
    assert len(rows) == 1
    row = rows[0]
    assert row.status == "success"
    assert row.endpoint == "chat.completions"
