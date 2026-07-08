"""Redis-backed exact-match + semantic cache.

Design summary (see ARCHITECTURE.md / ``docs/architecture.md`` for the full
rationale):

- **Exact-match** — canonicalised request bytes → SHA-256 → Redis ``SET ... EX``.
  Stores the full OpenAI-shaped response dict plus an embedded ``_meta`` field
  with the cached ``model_used``, ``usage``, and the originating API key id.
- **Semantic** — embed ``system_prompt + last_user_message`` via LiteLLM's
  ``aembedding``, store the embedding alongside the response in a Redis
  ``HSET`` bucket (``tp:sem:{api_key_id}:{model}``). Lookup loads the bucket,
  computes cosine similarity in numpy, returns the highest scorer above
  ``cache.semantic_threshold`` from config.

Both paths **fail open**: any Redis or LiteLLM embedding error is logged and
treated as a cache miss. The user request continues to LiteLLM normally.

Streaming is **bypassed** in Phase 2 — only ``stream=false`` calls hit the
cache. Tracked for Phase 2.5.

Cross-tenant isolation: every Redis key is namespaced by ``api_key_id``.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import secrets
import time
from dataclasses import dataclass, field
from typing import Any

import numpy as np
import redis.asyncio as aioredis
import structlog

from app.core.cache_config import get_cache_config
from app.schemas.chat import ChatCompletionRequest
from app.services.litellm_service import get_litellm_service
from app.utils.streaming import attr_or_key

log = structlog.get_logger(__name__)

# Keys with this prefix are owned by TokenPilot. Namespacing also helps with
# operational tools (``redis-cli --scan``).
_PREFIX = "tp"


# ---------------------------------------------------------------------------
# Data containers
# ---------------------------------------------------------------------------


@dataclass(slots=True)
class CacheHit:
    """Result returned by :meth:`CacheService.get` on a cache hit."""

    response: dict[str, Any]
    cache_type: str  # "exact" or "semantic"
    similarity: float | None = None
    cached_model_used: str | None = None
    cached_usage: dict[str, int] = field(default_factory=dict)


@dataclass(slots=True)
class _SemanticEntry:
    """Internal representation of one semantic bucket entry."""

    embedding: np.ndarray
    response: dict[str, Any]
    model_used: str
    prompt: str


# ---------------------------------------------------------------------------
# Request normalization
# ---------------------------------------------------------------------------


def _canonical_request_bytes(body: ChatCompletionRequest) -> bytes:
    """Render an OpenAI chat request into a canonical byte string.

    Excludes ``stream`` (cache key stability across streaming toggles),
    ``user`` (PII; different per caller; not a content signal), and any
    volatile metadata. Includes everything that changes the model's output:
    messages, temperature, top_p, seed, max_tokens, stop.
    """
    payload: dict[str, Any] = {
        "model": body.model,
        "messages": [m.model_dump() for m in body.messages],
        "temperature": body.temperature,
        "top_p": body.top_p,
        "seed": body.seed,
        "max_tokens": body.max_tokens,
        "stop": body.stop,
    }
    return _dumps(payload).encode("utf-8")


def _dumps(obj: Any) -> str:
    """JSON-dump with deterministic key ordering (no whitespace)."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), default=str)


def _semantic_prompt_text(body: ChatCompletionRequest) -> str:
    """Produce the text we embed for semantic lookup.

    Returns ``system_prompt + last_user_message`` (the system prompt is kept
    verbatim; only the user message tail is truncated to fit under
    ``semantic_max_input_chars``). Deterministic regardless of conversation
    length — longer context only adds noise to the embedding, but the system
    prompt often carries constraints ("Respond in French") that must survive.
    """
    sys_text = ""
    user_text = ""
    for msg in body.messages:
        role = msg.role
        content = (
            msg.content
            if isinstance(msg.content, str)
            else (
                json.dumps(msg.content, sort_keys=True, default=str)
                if msg.content is not None
                else ""
            )
        )
        if role == "system" and not sys_text:
            sys_text = content
        elif role == "user":
            user_text = content  # keep latest user message
    cfg = get_cache_config()
    sys_trim = sys_text.strip()
    user_trim = user_text.strip()
    # Budget: system + 2-char gap + user. Trim user FIRST when overflowing.
    budget = max(cfg.semantic_max_input_chars - len(sys_trim) - 2, 0)
    if len(user_trim) > budget:
        user_trim = user_trim[-budget:] if budget > 0 else ""
    return f"{sys_trim}\n\n{user_trim}".strip()


def has_tool_payload(body: ChatCompletionRequest) -> bool:
    """Cheaply check whether the request uses tool/function calling."""
    allowed = body.model_dump()
    return any(k in allowed for k in ("tools", "tool_choice", "functions"))


# ---------------------------------------------------------------------------
# CacheService
# ---------------------------------------------------------------------------


class CacheService:
    """Fail-open Redis cache for the gateway.

    The instance holds a long-lived :class:`redis.asyncio.Redis` connection
    pool. Construction is lazy (``__init__`` only stores the settings); the
    pool is opened on the first call to :meth:`_conn`.
    """

    def __init__(self, *, redis_client: aioredis.Redis | None = None) -> None:
        self._cfg = get_cache_config()
        self._redis: aioredis.Redis | None = redis_client
        self._owns_client = redis_client is None

    # -- connection helpers --------------------------------------------------

    async def _conn(self) -> aioredis.Redis | None:
        """Return a working Redis client or ``None`` if disabled/unreachable.

        Caches the underlying client after the first successful connection.
        On any connection error returns ``None``; callers should treat that
        as a cache miss (fail-open).
        """
        if not self._cfg.enabled:
            return None
        if self._redis is not None:
            return self._redis
        try:
            client = aioredis.from_url(
                self._cfg.redis_url,
                encoding="utf-8",
                decode_responses=True,
                socket_connect_timeout=2,
                socket_timeout=2,
            )
            await client.ping()
        except Exception as exc:
            log.warning("cache_redis_unreachable", error=str(exc))
            return None
        self._redis = client
        return client

    async def aclose(self) -> None:
        """Close the underlying Redis client. Safe to call multiple times."""
        if self._redis is not None and self._owns_client:
            try:
                await self._redis.aclose()
            except Exception:  # pragma: no cover
                pass
            self._redis = None

    # -- key derivation ------------------------------------------------------

    def _exact_key(self, api_key_id: str, body: ChatCompletionRequest) -> str:
        canon = _canonical_request_bytes(body)
        digest = hashlib.sha256(
            f"{api_key_id}|{body.model}|".encode() + canon
        ).hexdigest()
        return f"{_PREFIX}:ex:{api_key_id}:{body.model}:{digest}"

    def _semantic_bucket(self, api_key_id: str, model: str) -> str:
        return f"{_PREFIX}:sem:{api_key_id}:{model}"

    # -- exact match ---------------------------------------------------------

    async def get_exact(
        self, api_key_id: str, body: ChatCompletionRequest
    ) -> CacheHit | None:
        """Return a hit on exact key, else ``None``. Fail-open on any error."""
        client = await self._conn()
        if client is None:
            return None
        key = self._exact_key(api_key_id, body)
        try:
            raw = await client.get(key)
        except Exception as exc:
            log.warning("cache_get_exact_failed", key=key, error=str(exc))
            return None
        if not raw:
            return None
        try:
            payload = json.loads(raw)
        except Exception:
            return None
        return _hit_from_payload(payload, cache_type="exact", similarity=None)

    async def put_exact(
        self,
        api_key_id: str,
        body: ChatCompletionRequest,
        response: dict[str, Any],
        ttl_seconds: int | None = None,
    ) -> None:
        """Store ``response`` under the canonical exact key. No-op on failure."""
        client = await self._conn()
        if client is None:
            return
        ttl = (
            ttl_seconds
            if ttl_seconds is not None
            else self._cfg.exact_default_ttl_seconds
        )
        key = self._exact_key(api_key_id, body)
        payload = _build_payload(response, cache_type="exact")
        try:
            await client.set(key, _dumps(payload), ex=ttl)
        except Exception as exc:
            log.warning("cache_put_exact_failed", key=key, error=str(exc))

    # -- semantic ------------------------------------------------------------

    async def get_semantic(
        self, api_key_id: str, body: ChatCompletionRequest
    ) -> CacheHit | None:
        """Cosine-similarity lookup against a per-key semantic bucket."""
        client = await self._conn()
        if client is None:
            return None

        prompt = _semantic_prompt_text(body)
        if not prompt:
            return None

        embedding = await self._embed(prompt)
        if embedding is None:
            return None

        bucket = self._semantic_bucket(api_key_id, body.model)
        try:
            entries = await self._load_bucket(client, bucket)
        except Exception as exc:
            log.warning("cache_get_semantic_failed", bucket=bucket, error=str(exc))
            return None

        if not entries:
            return None

        target = embedding
        best_score = -1.0
        best_entry: _SemanticEntry | None = None
        for entry in entries:
            score = _cosine(target, entry.embedding)
            if score > best_score:
                best_score = score
                best_entry = entry

        if best_entry is None or best_score < self._cfg.semantic_threshold:
            return None
        return _hit_from_payload(
            {
                "response": best_entry.response,
                "model_used": best_entry.model_used,
            },
            cache_type="semantic",
            similarity=float(best_score),
        )

    async def put_semantic(
        self,
        api_key_id: str,
        body: ChatCompletionRequest,
        response: dict[str, Any],
        ttl_seconds: int | None = None,
    ) -> None:
        """Embed the prompt and store response + embedding in the bucket."""
        client = await self._conn()
        if client is None:
            return
        prompt = _semantic_prompt_text(body)
        if not prompt:
            return
        embedding = await self._embed(prompt)
        if embedding is None:
            log.info("cache_skip_semantic_put", reason="embed_failed")
            return

        ttl = (
            ttl_seconds
            if ttl_seconds is not None
            else self._cfg.semantic_default_ttl_seconds
        )
        bucket = self._semantic_bucket(api_key_id, body.model)
        entry = {
            "id": secrets.token_hex(8),
            "embedding": embedding.tolist(),
            "prompt": prompt,
            "response": response,
            "model_used": str(
                attr_or_key(response, "model", body.model) or body.model
            ),
            "created_at": int(time.time()),
        }
        try:
            pipe = client.pipeline()
            pipe.hset(bucket, entry["id"], _dumps(entry))
            pipe.expire(bucket, ttl)
            pipe.hlen(bucket)
            results = await pipe.execute()
            bucket_len = int(results[-1]) if results else 0
            await self._maybe_trim_oldest(client, bucket, bucket_len)
        except Exception as exc:
            log.warning(
                "cache_put_semantic_failed", bucket=bucket, error=str(exc)
            )

    async def _embed(self, text: str) -> np.ndarray | None:
        """Call LiteLLM embedding with timeout. ``None`` on any failure."""
        service = get_litellm_service()
        try:
            response = await asyncio.wait_for(
                service.aembedding(
                    model=self._cfg.embedding_model,
                    input=[text],
                    encoding_format="float",
                ),
                timeout=self._cfg.embedding_timeout_seconds,
            )
        except Exception as exc:
            log.warning("cache_embed_failed", error=str(exc))
            return None

        items = attr_or_key(response, "data", []) or []
        if not items:
            return None
        vec = attr_or_key(items[0], "embedding", None)
        if not vec:
            return None
        try:
            arr = np.asarray(vec, dtype=np.float32)
        except Exception:
            return None
        norm = float(np.linalg.norm(arr))
        if norm == 0.0:
            return None
        return arr / norm

    async def _load_bucket(
        self, client: aioredis.Redis, bucket: str
    ) -> list[_SemanticEntry]:
        """Load up to ``semantic_max_scan`` semantic entries from a bucket."""
        cfg = self._cfg
        out: list[_SemanticEntry] = []
        cursor = 0
        remaining = cfg.semantic_max_scan
        while remaining > 0:
            cursor, batch = await client.hscan(
                bucket, cursor=cursor, count=min(remaining, 100)
            )
            # Phase 2 always constructs the redis client with
            # ``decode_responses=True``, which forces ``hscan`` to return a
            # dict. If a future redis-py variant returns a different shape,
            # skip the batch instead of crashing — cached entries are best-effort.
            if not isinstance(batch, dict):
                if cursor == 0:
                    break
                continue
            for _field, raw in batch.items():
                try:
                    entry = json.loads(raw)
                    emb = np.asarray(entry.get("embedding", []), dtype=np.float32)
                    norm = float(np.linalg.norm(emb))
                    if norm == 0.0:
                        continue
                    out.append(
                        _SemanticEntry(
                            embedding=emb / norm,
                            response=entry.get("response", {}),
                            model_used=entry.get("model_used", ""),
                            prompt=entry.get("prompt", ""),
                        )
                    )
                except Exception:
                    continue
                remaining -= 1
                if remaining <= 0:
                    break
            if cursor == 0:
                break
        return out

    async def _maybe_trim_oldest(
        self, client: aioredis.Redis, bucket: str, current_size: int
    ) -> None:
        """Cap the bucket at ``semantic_max_scan * 2`` entries by trimming oldest.

        Redis's ``HKEYS`` returns entries in insertion order, which approximates
        ``oldest first`` on Redis 7+. We intentionally don't LRU because that
        would require touching every entry to read last-access time.
        """
        cap = self._cfg.semantic_max_scan * 2
        if current_size <= cap:
            return
        try:
            keys = list(await client.hkeys(bucket))
            victims = keys[: current_size - cap]
            if victims:
                await client.hdel(bucket, *victims)
        except Exception:  # pragma: no cover
            pass


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _hit_from_payload(
    payload: dict[str, Any], *, cache_type: str, similarity: float | None
) -> CacheHit:
    return CacheHit(
        response=payload.get("response", {}),
        cache_type=cache_type,
        similarity=similarity,
        cached_model_used=payload.get("model_used"),
        cached_usage=payload.get("usage", {})
        if isinstance(payload.get("usage"), dict)
        else {},
    )


def _build_payload(response: dict[str, Any], *, cache_type: str) -> dict[str, Any]:
    """Pick the cacheable subset of a LiteLLM ``ModelResponse`` dict."""
    usage = response.get("usage") if isinstance(response, dict) else None
    return {
        "cache_type": cache_type,
        "model_used": response.get("model") if isinstance(response, dict) else None,
        "usage": usage if isinstance(usage, dict) else {},
        "response": response,
    }


def _cosine(a: np.ndarray, b: np.ndarray) -> float:
    """Cosine similarity for pre-normalised L2 unit vectors → dot product."""
    if a.shape != b.shape:
        return -1.0
    return float(np.dot(a, b))


# ---------------------------------------------------------------------------
# FastAPI dependency factory
# ---------------------------------------------------------------------------


_singleton: CacheService | None = None


def get_cache_service() -> CacheService:
    """FastAPI dependency. Returns a singleton :class:`CacheService`."""
    global _singleton
    if _singleton is None:
        _singleton = CacheService()
    return _singleton


async def close_cache_service() -> None:
    """Lifespan hook: shut down the Redis connection pool cleanly."""
    global _singleton
    if _singleton is not None:
        await _singleton.aclose()
        _singleton = None


__all__ = ["CacheService", "CacheHit", "get_cache_service", "close_cache_service"]
