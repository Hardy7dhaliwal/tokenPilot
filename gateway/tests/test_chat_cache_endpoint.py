"""Endpoint-level cache tests against the FastAPI app (no Postgres).

Uses ``fakeredis`` for the cache backend and a mocked LiteLLM service so
cache HIT / MISS / BYPASS behaviour can be observed end-to-end. The Auth
dependency is overridden and LiteLLM is stubbed.

TestClient + BackgroundTask timing note: Starlette's TestClient runs the
HTTP response synchronously, but a ``BackgroundTask`` attached to a
``JSONResponse`` is dispatched via ``asyncio.create_task`` — it is NOT
guaranteed to complete before ``client.post(...)`` returns. To verify the
HIT path deterministically we prime the cache directly via the same
``CacheService`` instance. The MISS path is also tested directly to prove
the endpoint emits the right header without depending on BG timing.
"""
from __future__ import annotations

import asyncio
from typing import Any
from unittest.mock import MagicMock

import fakeredis.aioredis as fakeredis
import pytest
from fastapi.testclient import TestClient

from app.api.deps import get_current_api_key
from app.schemas.chat import ChatCompletionRequest
from app.services.cache_service import CacheService

# ---------------------------------------------------------------------------
# Stubs
# ---------------------------------------------------------------------------


class _StubApiKey:
    """Minimal APIKey-shaped object that satisfies the chat endpoint."""

    def __init__(self) -> None:
        import uuid
        self.id = uuid.UUID("00000000-0000-0000-0000-000000000001")
        self.name = "test"
        self.is_active = True
        self.exact_cache_ttl = None
        self.semantic_cache_ttl = None


def _stub_session_factory():
    """A no-op async DB session context manager (Phase 2 chat endpoint
    also requires ``SessionDep`` via the logger)."""
    from contextlib import asynccontextmanager

    class _StubSession:
        async def flush(self) -> None: ...

        async def commit(self) -> None: ...

        async def rollback(self) -> None: ...

        async def execute(self, *_a, **_kw):
            return MagicMock()

        async def get(self, *_a, **_kw):
            return None

        def add(self, _r) -> None: ...

    @asynccontextmanager
    async def _cm():
        yield _StubSession()

    return _cm


def _make_response_dict(content: str = "hi there") -> dict[str, Any]:
    return {
        "id": "chatcmpl-stub",
        "object": "chat.completion",
        "created": 1700000000,
        "model": "gpt-4o-mini",
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": content},
                "finish_reason": "stop",
            }
        ],
        "usage": {"prompt_tokens": 1, "completion_tokens": 2, "total_tokens": 3},
    }


def _patch_litellm(monkeypatch, response_dict: dict[str, Any]):
    """Stub the underlying ``litellm.acompletion`` coroutine.

    The mock also records the invocation count so tests can assert that the
    higher layer short-circuited correctly.
    """
    mock_response = MagicMock()
    mock_response.model_dump = MagicMock(return_value=response_dict)
    mock_response.usage.prompt_tokens = 1
    mock_response.usage.completion_tokens = 2
    mock_response.usage.total_tokens = 3
    mock_response.model = "gpt-4o-mini"

    state = {"calls": 0}

    async def _acompletion(**_kw):
        state["calls"] += 1
        return mock_response

    monkeypatch.setattr("litellm.acompletion", _acompletion)
    return state


def _post_body() -> dict[str, Any]:
    return {
        "model": "gpt-4o-mini",
        "messages": [{"role": "user", "content": "hi"}],
    }


# ---------------------------------------------------------------------------
# Fixture: short-lived FastAPI app with stubs
# ---------------------------------------------------------------------------


@pytest.fixture
def client(monkeypatch):
    from app.api.deps import get_session as _dep_get_session
    from app.main import create_app
    from app.services import cache_service as cs_mod

    fake_db_session_cm = _stub_session_factory()

    async def _override_session():
        async with fake_db_session_cm() as s:
            yield s

    async def _override_api_key() -> _StubApiKey:
        return _StubApiKey()

    app = create_app()
    app.dependency_overrides[_dep_get_session] = _override_session
    # FastAPI resolves Annotated[X, Depends(f)] by the inner dependency `f`,
    # so override the callable, not the alias.
    app.dependency_overrides[get_current_api_key] = _override_api_key

    # Reset the global cache singleton so each test gets a clean
    # fakeredis-backed CacheService.
    monkeypatch.setattr(cs_mod, "_singleton", None)
    fake_redis = fakeredis.FakeRedis(decode_responses=True)
    test_cache = CacheService(redis_client=fake_redis)
    monkeypatch.setattr(cs_mod, "_singleton", test_cache)

    return TestClient(app), fake_redis, test_cache


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


def test_bypass_header_emits_bypass_header_and_skips_cache(
    client, monkeypatch
) -> None:
    test_client, _fake_redis, test_cache = client
    state = _patch_litellm(monkeypatch, _make_response_dict())

    # Prime the cache so we can prove the header overrides a hit.
    body_obj = ChatCompletionRequest.model_validate(_post_body())
    asyncio.run(
        test_cache.put_exact("k1", body_obj, _make_response_dict("cached"), ttl_seconds=60)
    )

    # Bypass header set → result MUST be BYPASS, cache skipped, LiteLLM called.
    r = test_client.post(
        "/v1/chat/completions",
        json=_post_body(),
        headers={"x-tokenpilot-no-cache": "true"},
    )
    assert r.status_code == 200
    assert r.headers["x-tokenpilot-cache"] == "BYPASS"
    assert state["calls"] == 1
    # Content came from the LiteLLM mock, NOT from the cached response.
    assert r.json()["choices"][0]["message"]["content"] == "hi there"


def test_tool_payload_emits_bypass_header(client, monkeypatch) -> None:
    test_client, _fake_redis, _test_cache = client
    _patch_litellm(monkeypatch, _make_response_dict())

    body = _post_body() | {
        "tools": [{"type": "function", "function": {"name": "f"}}],
    }
    r = test_client.post("/v1/chat/completions", json=body)
    assert r.status_code == 200
    # Tools always bypass the cache in Phase 2 — header must say BYPASS.
    assert r.headers["x-tokenpilot-cache"] == "BYPASS"


def test_cache_disabled_emits_bypass_header(client, monkeypatch) -> None:
    """When ``features.cache`` is off the header MUST be BYPASS for non-stream."""
    test_client, _fake_redis, _test_cache = client
    _patch_litellm(monkeypatch, _make_response_dict())
    monkeypatch.setattr(
        "app.api.v1.chat.get_settings",
        lambda: _settings_with_cache_off(),
    )
    # Force re-import to refresh the property: easier to patch the constant.
    import app.api.v1.chat as chat_mod

    monkeypatch.setattr(chat_mod, "_cache_feature_enabled", lambda: False)

    r = test_client.post("/v1/chat/completions", json=_post_body())
    assert r.status_code == 200
    assert r.headers["x-tokenpilot-cache"] == "BYPASS"


def _settings_with_cache_off():
    """A settings stub with ``features.cache = False``."""

    class _S:
        features = {"cache": False}
    return _S()


def test_cache_hit_returns_validated_response_shape(
    client, monkeypatch
) -> None:
    """Exact-cache HIT path: header is ``HIT`` and body matches what was primed."""
    test_client, _fake_redis, test_cache = client
    state = _patch_litellm(monkeypatch, _make_response_dict("from-llm"))

    # Prime via direct call to avoid the BackgroundTask timing issue in
    # TestClient (BackgroundTasks run via asyncio.create_task and may not
    # finish before the next request returns in sync test mode).
    body_obj = ChatCompletionRequest.model_validate(_post_body())
    asyncio.run(
        test_cache.put_exact(
            str(_StubApiKey().id), body_obj, _make_response_dict("from-cache"), ttl_seconds=60
        )
    )

    r = test_client.post("/v1/chat/completions", json=_post_body())
    assert r.status_code == 200
    assert r.headers["x-tokenpilot-cache"] == "HIT"
    assert r.headers["x-tokenpilot-cache-type"] == "exact"
    assert r.json()["choices"][0]["message"]["content"] == "from-cache"
    # Critical: LiteLLM was NOT called because the cache short-circuited.
    assert state["calls"] == 0


def test_cache_miss_emits_miss_header(client, monkeypatch) -> None:
    """On miss the header MUST be ``MISS`` and LiteLLM is invoked."""
    test_client, _fake_redis, _test_cache = client
    _patch_litellm(monkeypatch, _make_response_dict())

    # No priming: cache is empty.
    r = test_client.post("/v1/chat/completions", json=_post_body())
    assert r.status_code == 200
    assert r.headers["x-tokenpilot-cache"] == "MISS"


def test_streaming_response_emits_bypass_header(client, monkeypatch) -> None:
    test_client, _fake_redis, _test_cache = client

    # LiteLLM mock that returns an async iterator instead of a response.
    async def _aaiter():
        chunk = MagicMock()
        chunk.choices = [MagicMock()]
        chunk.choices[0].delta.content = "ok"
        chunk.choices[0].delta.role = "assistant"
        chunk.choices[0].index = 0
        chunk.choices[0].finish_reason = None
        chunk.created = 1700000000
        chunk.id = "chatcmpl-x"
        chunk.model = "gpt-4o-mini"
        chunk.usage = None
        yield chunk

    async def _acompletion(**_kw):
        return _aaiter()

    monkeypatch.setattr("litellm.acompletion", _acompletion)

    body = _post_body() | {"stream": True}
    with test_client.stream("POST", "/v1/chat/completions", json=body) as r:
        assert r.status_code == 200
        assert r.headers["x-tokenpilot-cache"] == "BYPASS"
        # Consume the body so the background log task can complete.
        for _ in r.iter_lines():
            pass
