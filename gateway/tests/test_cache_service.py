"""Unit tests for the Phase 2 ``CacheService``.

Uses ``fakeredis.aioredis`` so tests are deterministic without a real Redis
container. Embedding calls are mocked.

No PostgreSQL dependency — pure cache logic.
"""
from __future__ import annotations

from typing import Any
from unittest.mock import patch

import fakeredis.aioredis as fakeredis
import pytest

from app.core.cache_config import get_cache_config
from app.schemas.chat import ChatCompletionRequest, ChatMessage
from app.services.cache_service import CacheService, _semantic_prompt_text, has_tool_payload

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def fake_redis():
    client = fakeredis.FakeRedis(decode_responses=True)
    yield client
    # fakeredis auto-cleans; explicit close is harmless.
    try:
        import asyncio
        asyncio.get_event_loop().run_until_complete(client.aclose())
    except Exception:
        pass


@pytest.fixture
def cache_service(fake_redis) -> CacheService:
    # Bypass the constructor's ``from_url(...)`` ping: inject a fakeredis client.
    return CacheService(redis_client=fake_redis)


def _make_body(
    *,
    prompt: str = "Hello",
    system: str | None = None,
    model: str = "gpt-4o-mini",
    temperature: float | None = 0.7,
    seed: int | None = None,
) -> ChatCompletionRequest:
    msgs: list[ChatMessage] = []
    if system:
        msgs.append(ChatMessage(role="system", content=system))
    msgs.append(ChatMessage(role="user", content=prompt))
    return ChatCompletionRequest(
        model=model,
        messages=msgs,
        temperature=temperature,
        seed=seed,
    )


def _fake_embedding_response(vec: list[float]) -> dict[str, Any]:
    return {
        "object": "list",
        "data": [{"object": "embedding", "embedding": vec, "index": 0}],
        "model": "text-embedding-3-small",
        "usage": {"prompt_tokens": 1, "total_tokens": 1},
    }


# ---------------------------------------------------------------------------
# Normalization
# ---------------------------------------------------------------------------


def test_semantic_prompt_text_picks_system_and_last_user() -> None:
    body = _make_body(
        system="You are concise.",
        prompt="first user message",
    )
    # Add a second user message; only the last one should survive.
    body.messages.append(ChatMessage(role="user", content="second user message"))
    assert _semantic_prompt_text(body) == "You are concise.\n\nsecond user message"


def test_semantic_prompt_text_no_system() -> None:
    body = _make_body(prompt="hi")
    assert _semantic_prompt_text(body) == "hi"


def test_semantic_prompt_text_truncates_when_huge() -> None:
    cfg = get_cache_config()
    big = "x" * (cfg.semantic_max_input_chars + 100)
    body = _make_body(prompt=big)
    out = _semantic_prompt_text(body)
    assert len(out) <= cfg.semantic_max_input_chars


def test_has_tool_payload_positive() -> None:
    body = _make_body().model_copy(
        update={"tools": [{"type": "function", "function": {"name": "x"}}]}
    )
    # ``ChatCompletionRequest`` uses ``extra="allow"`` so a runtime copy works.
    body_dict = ChatCompletionRequest.model_validate(
        {
            **body.model_dump(),
            "tools": [{"type": "function", "function": {"name": "x"}}],
        }
    )
    assert has_tool_payload(body_dict) is True


def test_has_tool_payload_negative() -> None:
    assert has_tool_payload(_make_body()) is False


# ---------------------------------------------------------------------------
# Exact match
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_exact_get_miss_when_no_entry(cache_service, fake_redis) -> None:
    body = _make_body()
    hit = await cache_service.get_exact("k1", body)
    assert hit is None


@pytest.mark.asyncio
async def test_exact_put_then_get_hit(cache_service) -> None:
    body = _make_body(prompt="exact-key test")
    stored = {
        "id": "chatcmpl-x",
        "model": body.model,
        "choices": [{"index": 0, "message": {"role": "assistant", "content": "hi"},
                     "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
    }
    await cache_service.put_exact("k1", body, stored, ttl_seconds=10)
    hit = await cache_service.get_exact("k1", body)
    assert hit is not None
    assert hit.cache_type == "exact"
    assert hit.response == stored
    assert hit.cached_usage["total_tokens"] == 2


@pytest.mark.asyncio
async def test_exact_keys_are_namespaced_per_api_key(cache_service) -> None:
    body = _make_body()
    stored = {"id": "c", "choices": [], "model": body.model}
    await cache_service.put_exact("k1", body, stored, ttl_seconds=10)
    await cache_service.put_exact("k2", body, stored, ttl_seconds=10)
    # Both should be retrievable independently.
    assert (await cache_service.get_exact("k1", body)) is not None
    assert (await cache_service.get_exact("k2", body)) is not None
    # And a fresh api_key sees nothing.
    assert (await cache_service.get_exact("k3", body)) is None


@pytest.mark.asyncio
async def test_exact_put_respects_ttl(cache_service, fake_redis) -> None:
    body = _make_body()
    await cache_service.put_exact("k1", body, {"x": 1}, ttl_seconds=60)
    key = cache_service._exact_key("k1", body)
    assert await fake_redis.ttl(key) == 60


@pytest.mark.asyncio
async def test_exact_hit_drops_user_field_to_avoid_collision(cache_service) -> None:
    a = _make_body()
    b = _make_body()
    a_dict = ChatCompletionRequest.model_validate({**a.model_dump(), "user": "alice"})
    b_dict = ChatCompletionRequest.model_validate({**b.model_dump(), "user": "bob"})
    stored = {"x": 1}
    # ``user`` is intentionally excluded from the cache key.
    await cache_service.put_exact("k1", a_dict, stored, ttl_seconds=10)
    hit = await cache_service.get_exact("k1", b_dict)
    assert hit is not None


# ---------------------------------------------------------------------------
# Semantic match (with mocked embedding)
# ---------------------------------------------------------------------------


def _patched_embed(text_to_vec: dict[str, list[float]]):
    """Return an awaitable that yields ``text_to_vec[text]`` from aembedding."""

    async def _aembedding(*, model: str, input: list[str], **kwargs):
        text = input[0]
        if text not in text_to_vec:
            raise RuntimeError(f"no fake embedding for: {text[:40]}")
        return _fake_embedding_response(text_to_vec[text])

    return _aembedding


@pytest.mark.asyncio
async def test_semantic_miss_below_threshold(cache_service, fake_redis) -> None:
    # Seed bucket with a strongly-different vector.
    body_a = _make_body(prompt="alpha bravo charlie")
    body_b = _make_body(prompt="completely different text")
    # Make them very far apart in the embedding space.
    vectors = {
        "alpha bravo charlie": [1.0, 0.0, 0.0],
        "completely different text": [0.0, 1.0, 0.0],
    }
    with patch(
        "app.services.cache_service.get_litellm_service"
    ) as svc_mock:
        svc_mock.return_value.aembedding = _patched_embed(vectors)
        await cache_service.put_semantic("k1", body_a, {"model": body_a.model})
        hit = await cache_service.get_semantic("k1", body_b)
    assert hit is None  # cosine ~ 0 < 0.97


@pytest.mark.asyncio
async def test_semantic_hit_above_threshold(cache_service, fake_redis) -> None:
    body_a = _make_body(prompt="paraphrase one")
    body_b = _make_body(prompt="paraphrase two")
    # Near-identical vectors → cosine ~ 1.0.
    vectors = {
        "paraphrase one": [1.0, 0.0, 0.0],
        "paraphrase two": [0.9999, 0.0001, 0.0],
    }
    with patch(
        "app.services.cache_service.get_litellm_service"
    ) as svc_mock:
        svc_mock.return_value.aembedding = _patched_embed(vectors)
        await cache_service.put_semantic("k1", body_a, {"model": body_a.model})
        hit = await cache_service.get_semantic("k1", body_b)
    assert hit is not None
    assert hit.cache_type == "semantic"
    assert hit.similarity is not None and hit.similarity > 0.97


@pytest.mark.asyncio
async def test_semantic_lookup_namespaced_per_api_key(cache_service) -> None:
    body = _make_body(prompt="nspace")
    vectors = {"nspace": [1.0, 0.0, 0.0]}
    with patch(
        "app.services.cache_service.get_litellm_service"
    ) as svc_mock:
        svc_mock.return_value.aembedding = _patched_embed(vectors)
        await cache_service.put_semantic("k1", body, {"model": body.model})
        # Different API key sees nothing.
        hit = await cache_service.get_semantic("k2", body)
    assert hit is None


@pytest.mark.asyncio
async def test_semantic_fails_open_on_embed_failure(cache_service) -> None:
    body = _make_body()

    async def _broken(*, model: str, input: list[str], **kwargs):
        raise RuntimeError("network down")

    with patch(
        "app.services.cache_service.get_litellm_service"
    ) as svc_mock:
        svc_mock.return_value.aembedding = _broken
        miss = await cache_service.get_semantic("k1", body)
    assert miss is None  # fail open


# ---------------------------------------------------------------------------
# Cache disabled / Redis down
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_redis_unreachable_is_cache_miss(monkeypatch) -> None:
    """When the connection ping fails, all cache calls become no-ops."""
    from app.services import cache_service as cs_mod

    monkeypatch.setattr(cs_mod, "get_cache_config", lambda: _cfg_disabled())

    svc = CacheService(redis_client=_broken_redis())
    body = _make_body()
    assert (await svc.get_exact("k1", body)) is None
    # put_exact must not throw even with a dead client.
    await svc.put_exact("k1", body, {"x": 1}, ttl_seconds=10)


def _cfg_disabled():
    class _C:
        enabled = True  # master switch still on
        redis_url = "redis://localhost:6379/0"
        embedding_model = "openai/text-embedding-3-small"
        exact_default_ttl_seconds = 60
        semantic_default_ttl_seconds = 60
        semantic_threshold = 0.97
        semantic_max_scan = 500
        semantic_max_input_chars = 8000
        embedding_timeout_seconds = 1

    return _C()


def _broken_redis():
    class _R:
        async def ping(self):
            raise ConnectionError("redis down")

        async def get(self, *a, **kw):
            raise ConnectionError("redis down")

        async def set(self, *a, **kw):
            raise ConnectionError("redis down")

    return _R()


@pytest.mark.asyncio
async def test_cache_service_disabled_via_config(monkeypatch) -> None:
    """``cfg.enabled = False`` short-circuits everything."""
    class _Off:
        enabled = False
        redis_url = "redis://x"
        embedding_model = "x"
        exact_default_ttl_seconds = 60
        semantic_default_ttl_seconds = 60
        semantic_threshold = 0.97
        semantic_max_scan = 500
        semantic_max_input_chars = 8000
        embedding_timeout_seconds = 1

    from app.services import cache_service as cs_mod

    monkeypatch.setattr(cs_mod, "get_cache_config", lambda: _Off())

    svc = CacheService(redis_client=None)
    body = _make_body()
    assert (await svc.get_exact("k1", body)) is None
    assert (await svc.get_semantic("k1", body)) is None
    await svc.put_exact("k1", body, {"x": 1}, ttl_seconds=10)


# ---------------------------------------------------------------------------
# Bypass header semantics
# ---------------------------------------------------------------------------


def test_bypass_header_truthy() -> None:
    # Import the real implementation — tests pin behaviour, not a copy.
    from app.api.v1.chat import truthy_header

    assert truthy_header("true") is True
    assert truthy_header("TRUE") is True
    assert truthy_header("1") is True
    assert truthy_header("yes") is True
    assert truthy_header(" false ") is False
    assert truthy_header(None) is False
    assert truthy_header("") is False


# ---------------------------------------------------------------------------
# TTL override per API key
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_per_api_key_ttl_override_is_accepted(cache_service, fake_redis) -> None:
    """The chat endpoint forwards ``api_key.exact_cache_ttl`` to put_exact."""
    body = _make_body()
    await cache_service.put_exact("k1", body, {"x": 1}, ttl_seconds=42)
    key = cache_service._exact_key("k1", body)
    assert await fake_redis.ttl(key) == 42
