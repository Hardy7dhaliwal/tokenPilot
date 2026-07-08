"""Integration tests for non-streaming /v1/chat/completions."""
from __future__ import annotations

from decimal import Decimal

import litellm
import pytest
from sqlalchemy import select

from app.db.models import APIKey, Request
from tests.conftest import (
    make_chat_response,
    needs_postgres,
)

pytestmark = [needs_postgres, pytest.mark.asyncio]


async def _seed_key(db_session, raw: str, hsh: str, prefix: str) -> None:
    db_session.add(
        APIKey(key_hash=hsh, key_prefix=prefix, name="test-key", is_active=True)
    )
    await db_session.commit()


async def test_chat_completion_returns_openai_shape(
    client, db_session, new_api_key, monkeypatch
):
    raw, hsh, prefix = new_api_key
    await _seed_key(db_session, raw, hsh, prefix)

    fake_response = make_chat_response(content="Hello world", prompt_tokens=8)

    async def fake_acompletion(*, model, messages=None, stream=False, **kwargs):
        return fake_response

    monkeypatch.setattr(litellm, "acompletion", fake_acompletion)

    r = await client.post(
        "/v1/chat/completions",
        json={"model": "gpt-4o-mini", "messages": [{"role": "user", "content": "say hi"}]},
        headers={"Authorization": f"Bearer {raw}"},
    )
    assert r.status_code == 200
    body = r.json()
    assert body["object"] == "chat.completion"
    assert body["choices"][0]["message"]["content"] == "Hello world"
    assert body["usage"]["prompt_tokens"] == 8

    rows = (await db_session.execute(select(Request))).scalars().all()
    assert len(rows) == 1
    row = rows[0]
    assert row.status == "success"
    assert row.endpoint == "chat.completions"
    assert row.model_requested == "gpt-4o-mini"
    assert row.input_tokens == 8
    assert row.cost_total_usd is not None
    assert row.cost_total_usd > Decimal("0")


async def test_provider_error_returns_502_and_logs_failure(
    client, db_session, new_api_key, monkeypatch
):
    raw, hsh, prefix = new_api_key
    await _seed_key(db_session, raw, hsh, prefix)

    async def fake_acompletion(**kwargs):
        raise litellm.exceptions.APIError(
            "upstream down", llm_provider="openai", model="gpt-4o-mini"
        )

    monkeypatch.setattr(litellm, "acompletion", fake_acompletion)

    r = await client.post(
        "/v1/chat/completions",
        json={"model": "gpt-4o-mini", "messages": [{"role": "user", "content": "x"}]},
        headers={"Authorization": f"Bearer {raw}"},
    )
    assert r.status_code == 502
    rows = (await db_session.execute(select(Request))).scalars().all()
    assert len(rows) == 1
    assert rows[0].status == "error"
