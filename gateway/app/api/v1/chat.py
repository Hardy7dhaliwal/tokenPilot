"""POST /v1/chat/completions — OpenAI-compatible chat proxy.

Four layers sit between the request and the LiteLLM call:

1. **Cache** (Phase 2) — Redis exact-match + semantic lookup. On hit,
   returns the cached response immediately and ends the pipeline (so the
   router / compression / cascade are skipped entirely; the log row
   records ``cache_hit=True`` and the cost is zero).
2. **Compression** (Phase 4) — deterministic text reduction + history
   trimming. Runs immediately on a cache miss, mutates
   ``body.messages`` in-place so every downstream consumer (router,
   cascade, LiteLLM) sees the smaller prompt uniformly. The cache
   populator uses a pre-compression snapshot so cache keys stay aligned
   with the lookup key. Per-key opt-in: ``APIKey.enable_compression``.
3. **Complexity router** (Phase 3) — token-count tier → dispatched model
   mapping. Skipped on streaming. Runs after compression so the tier
   reflects the *compressed* prompt size.
4. **Cascade** (Phase 3) — escalate on trigger signals
   (``finish_reason=length``, ``content_filter``, empty content, hard
   failure). Skipped when ``APIKey.enable_cascade`` is False.

Headers on every response:

- ``X-Tokenpilot-Cache: HIT|MISS|BYPASS`` + ``X-Tokenpilot-Cache-Type`` /
  ``X-Tokenpilot-Cache-Similarity`` on cache hits.
- ``X-Tokenpilot-Router-Tier``, ``-Policy``, ``-Dispatched``,
  ``-Cascade-Attempted``, ``-Cascade-Escalated`` on every non-cache response.
- ``X-Tokenpilot-Compression-Applied``, ``-Tokens-Before``, ``-Tokens-After``,
  ``-Savings-USD`` on every non-cache response (populated even when
  compression was a no-op).
"""
from __future__ import annotations

import asyncio
import json
import time
from collections.abc import AsyncIterator
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from fastapi.responses import JSONResponse, StreamingResponse
from starlette.background import BackgroundTask
from starlette.responses import Response as StarletteResponse

from app.api.deps import APIKeyDep, SessionDep, get_request_ip
from app.core.compression_config import get_compression_config
from app.core.config import get_settings
from app.core.logging import get_logger
from app.core.pricing import get_price
from app.schemas.chat import ChatCompletionRequest
from app.services.cache_service import (
    CacheHit,
    CacheService,
    get_cache_service,
    has_tool_payload,
)
from app.services.cascade_runner import CascadeResult, CascadeRunner
from app.services.complexity_router import RoutingDecision, decide_route
from app.services.compression_service import (
    CompressionResult,
    CompressionService,
    get_compression_service,
)
from app.services.litellm_service import LiteLLMService, get_litellm_service
from app.services.providers import infer_provider
from app.services.request_logger import RequestLogger, log_request_stats
from app.utils.stats import RequestStats
from app.utils.streaming import (
    accumulate_usage,
    chunk_to_stream_dict,
    make_chunk_id,
)

router = APIRouter()
log = get_logger(__name__)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


# Fields that are handled explicitly by the endpoint and must never be
# forwarded through ``**kwargs``: ``model`` is passed separately (the
# CascadeRunner swaps it per attempt), ``messages`` is passed separately
# (compression mutates it), and ``stream`` is decided by the caller.
_NON_FORWARDED_FIELDS = frozenset({"model", "messages", "stream"})


def _model_kwargs(body: ChatCompletionRequest) -> dict[str, Any]:
    """Translate an OpenAI-shaped request into LiteLLM kwargs.

    Forwards every set field — including ``extra="allow"`` passthrough
    fields such as ``tools``, ``tool_choice``, and ``response_format`` —
    except the ones the endpoint handles explicitly. ``None`` values are
    dropped so provider defaults apply; LiteLLM's ``drop_params`` handles
    any field a given provider doesn't support.
    """
    kwargs = body.model_dump(exclude_none=True, exclude=set(_NON_FORWARDED_FIELDS))
    return kwargs


def _sse_json(payload: Any) -> str:
    """Compact JSON for SSE frames — OpenAI emits no separator whitespace."""
    return json.dumps(payload, separators=(",", ":"), default=str)


def _non_stream_response_to_dict(response: Any) -> dict[str, Any]:
    """Coerce a LiteLLM ``ModelResponse`` to a JSON-friendly dict matching OpenAI."""
    try:
        return response.model_dump(exclude_none=True)
    except Exception:
        return json.loads(response.json())


def _cache_feature_enabled() -> bool:
    return bool(get_settings().features.get("cache", False))


def truthy_header(value: str | None) -> bool:
    """Return True iff the header value counts as truthy (``true``/``1``/``yes``)."""
    if value is None:
        return False
    return value.strip().lower() in {"1", "true", "yes"}


def _is_cache_eligible(
    body: ChatCompletionRequest, *, features_cache: bool, bypass_cache: bool
) -> bool:
    """Composite eligibility check: feature flag + bypass header + stream + tools."""
    if not features_cache or bypass_cache or body.stream:
        return False
    return not has_tool_payload(body)


async def _run_compression(
    body: ChatCompletionRequest,
    *,
    enable_compression: bool,
    service: CompressionService,
) -> CompressionResult:
    """Apply compression to ``body.messages`` in place and return the metrics.

    Mutating ``body.messages`` is intentional — every downstream consumer
    (router / cascade / LiteLLM / cache populator) reads from the same
    object, so a single mutation propagates uniformly. The compression
    service returns the *new* list (possibly identical); we overwrite
    the attribute so any callers holding ``body.messages`` already see
    the compressed contents.
    """
    cfg = get_compression_config()
    if not cfg.enabled or not enable_compression or not body.messages:
        # Bypass: still produce a populated CompressionResult so headers
        # and the log row are consistent (savings = 0).
        if not body.messages:
            return CompressionResult(
                compression_applied=False, tokens_before=0, tokens_after=0
            )
        # Count tokens once for the analytics row.
        try:
            from litellm import token_counter as _litellm_counter

            flat = "\n".join(
                m.content if isinstance(m.content, str) else "" for m in body.messages
            )
            tokens = int(
                await asyncio.wait_for(
                    asyncio.to_thread(_litellm_counter, model=cfg.token_count_model, text=flat),
                    timeout=cfg.token_counter_timeout_seconds,
                )
            )
        except Exception:
            tokens = max(
                1,
                sum(
                    len(m.content) if isinstance(m.content, str) else 0
                    for m in body.messages
                )
                // 4,
            )
        return CompressionResult(
            compression_applied=False, tokens_before=tokens, tokens_after=tokens
        )

    new_messages, result = await service.compress(
        body.messages, enable_compression=True
    )
    body.messages = new_messages
    return result


def _compression_headers(result: CompressionResult, *, served_model: str) -> dict[str, str]:
    """Build the X-Tokenpilot-Compression-* header set.

    ``X-Tokenpilot-Compression-Savings-USD`` is computed at response
    build time against ``served_model`` because the compression pass
    itself is pricing-unaware. Falls back to ``0.000000`` when pricing
    is unknown (zero figures on the bill, not a hidden ``None``).
    """
    headers: dict[str, str] = {
        "X-Tokenpilot-Compression-Applied": "1" if result.compression_applied else "0",
        "X-Tokenpilot-Compression-Tokens-Before": str(result.tokens_before),
        "X-Tokenpilot-Compression-Tokens-After": str(result.tokens_after),
    }
    if result.tokens_before > result.tokens_after and served_model:
        try:
            price = get_price(served_model)
            if price is not None:
                # YAML pricing key is ``input_per_1k`` (USD / 1K tokens).
                delta = result.tokens_before - result.tokens_after
                savings = float(delta) * float(price["input_per_1k"]) / 1000.0
                headers["X-Tokenpilot-Compression-Savings-USD"] = f"{savings:.6f}"
            else:
                headers["X-Tokenpilot-Compression-Savings-USD"] = "0.000000"
        except Exception:
            headers["X-Tokenpilot-Compression-Savings-USD"] = "0.000000"
    else:
        headers["X-Tokenpilot-Compression-Savings-USD"] = "0.000000"
    return headers


def _make_cache_populator(
    *,
    cache: CacheService,
    api_key_id: str,
    body: ChatCompletionRequest,
    response_dict: dict[str, Any],
    exact_ttl: int | None,
    semantic_ttl: int | None,
):
    """Return an async callable that populates both cache layers (BackgroundTask)."""

    async def _populate() -> None:
        try:
            await cache.put_exact(api_key_id, body, response_dict, ttl_seconds=exact_ttl)
        except Exception as exc:
            log.warning("cache_put_exact_failed", error=str(exc))
        try:
            await cache.put_semantic(
                api_key_id, body, response_dict, ttl_seconds=semantic_ttl
            )
        except Exception as exc:
            log.warning("cache_put_semantic_failed", error=str(exc))

    return _populate


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


@router.post("/chat/completions")
async def chat_completions(
    body: ChatCompletionRequest,
    request: Request,
    api_key: APIKeyDep,
    session: SessionDep,
    service: Annotated[LiteLLMService, Depends(get_litellm_service)],
    cache: Annotated[CacheService, Depends(get_cache_service)],
    compression_svc: Annotated[CompressionService, Depends(get_compression_service)],
    x_tokenpilot_no_cache: Annotated[str | None, Header()] = None,
):
    """Proxy an OpenAI ChatCompletion request through LiteLLM."""
    started_at = time.perf_counter()
    client_request_id = request.headers.get("x-request-id")
    request_ip = get_request_ip(request)
    user_agent = request.headers.get("user-agent")

    bypass_cache = truthy_header(x_tokenpilot_no_cache)
    features_cache = _cache_feature_enabled()
    cache_eligible = _is_cache_eligible(
        body, features_cache=features_cache, bypass_cache=bypass_cache
    )

    if cache_eligible:
        try:
            hit = await _try_cache_hit(
                cache=cache, api_key_id=str(api_key.id), body=body
            )
        except Exception as exc:  # pragma: no cover — defensive
            log.warning("cache_lookup_unexpected_error", error=str(exc))
            hit = None
        if hit is not None:
            return await _return_cache_hit(
                hit=hit,
                body=body,
                api_key=api_key,
                session=session,
                started_at=started_at,
                client_request_id=client_request_id,
                request_ip=request_ip,
                user_agent=user_agent,
            )

    if not body.stream:
        return await _non_stream(
            body=body,
            api_key=api_key,
            session=session,
            service=service,
            cache=cache,
            compression_svc=compression_svc,
            cache_eligible=cache_eligible,
            started_at=started_at,
            client_request_id=client_request_id,
            request_ip=request_ip,
            user_agent=user_agent,
        )

    return await _stream(
        body=body,
        api_key=api_key,
        service=service,
        compression_svc=compression_svc,
        started_at=started_at,
        client_request_id=client_request_id,
        request_ip=request_ip,
        user_agent=user_agent,
    )


# ---------------------------------------------------------------------------
# Cache helpers
# ---------------------------------------------------------------------------


async def _try_cache_hit(
    *,
    cache: CacheService,
    api_key_id: str,
    body: ChatCompletionRequest,
) -> CacheHit | None:
    """Try exact → semantic. Returns a :class:`CacheHit` or ``None``."""
    try:
        hit = await cache.get_exact(api_key_id, body)
        if hit is not None:
            return hit
    except Exception as exc:
        log.warning("cache_lookup_exact_error", error=str(exc))

    try:
        hit = await cache.get_semantic(api_key_id, body)
        if hit is not None:
            return hit
    except Exception as exc:
        log.warning("cache_lookup_semantic_error", error=str(exc))

    return None


async def _return_cache_hit(
    *,
    hit: CacheHit,
    body: ChatCompletionRequest,
    api_key,
    session,
    started_at: float,
    client_request_id: str | None,
    request_ip: str | None,
    user_agent: str | None,
) -> StarletteResponse:
    """Return a cached response + headers + a hit log row.

    Cache hits FULLY BYPASS the complexity router and the compression
    service — we already paid for the response (even if at zero marginal
    cost), and there's no point re-tiering or re-compressing.
    """
    cached_response = dict(hit.response)
    if "usage" not in cached_response and hit.cached_usage:
        cached_response["usage"] = hit.cached_usage

    model_used = hit.cached_model_used or body.model
    usage = cached_response.get("usage") or {}
    input_tokens = int(usage.get("prompt_tokens") or 0) or None
    output_tokens = int(usage.get("completion_tokens") or 0) or None

    headers = {
        "X-Tokenpilot-Cache": "HIT",
        "X-Tokenpilot-Cache-Type": hit.cache_type,
    }
    if hit.similarity is not None:
        headers["X-Tokenpilot-Cache-Similarity"] = f"{hit.similarity:.4f}"

    await RequestLogger(session).log_request(
        api_key_id=api_key.id,
        client_request_id=client_request_id,
        endpoint="chat.completions",
        model_requested=body.model,
        model_used=model_used,
        provider=infer_provider(model_used),
        status="success",
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        latency_ms=int((time.perf_counter() - started_at) * 1000),
        request_ip=request_ip,
        user_agent=user_agent,
        cache_hit=True,
        cache_type=hit.cache_type,
        cache_similarity=hit.similarity,
    )

    payload = json.dumps(cached_response, default=str).encode("utf-8")
    return StarletteResponse(
        content=payload,
        media_type="application/json",
        headers=headers,
    )


def _router_headers(
    *, decision: RoutingDecision, result: CascadeResult | None
) -> dict[str, str]:
    """Build the X-Tokenpilot-Router-* header set for the response."""
    out: dict[str, str] = {
        "X-Tokenpilot-Router-Policy": decision.policy,
        "X-Tokenpilot-Router-Tier": str(result.tier if result else decision.tier),
    }
    out["X-Tokenpilot-Router-Dispatched"] = (
        result.final_model if result else decision.dispatched_model
    )
    if result is not None:
        out["X-Tokenpilot-Router-Cascade-Attempted"] = (
            "1" if result.cascade_attempted else "0"
        )
        out["X-Tokenpilot-Router-Cascade-Escalated"] = (
            "1" if result.cascade_escalated else "0"
        )
    return out


# ---------------------------------------------------------------------------
# Non-streaming path
# ---------------------------------------------------------------------------


async def _non_stream(
    *,
    body: ChatCompletionRequest,
    api_key,
    session,
    service: LiteLLMService,
    cache: CacheService,
    compression_svc: CompressionService,
    cache_eligible: bool,
    started_at: float,
    client_request_id: str | None,
    request_ip: str | None,
    user_agent: str | None,
):
    # Initialised before the try so the error path below can always
    # reference it even if ``_run_compression`` itself raises (code-review
    # blocker: a NameError previously masked log-row writes on early
    # failures).
    compression = CompressionResult(
        compression_applied=False, tokens_before=0, tokens_after=0
    )
    # Snapshot the body BEFORE compression mutates ``body.messages``. The
    # cache lookup earlier in the pipeline keyed on the original messages,
    # so the populate step must use the same key — otherwise entries are
    # stored under the compressed key and future lookups never hit.
    cache_body = body.model_copy() if cache_eligible else None
    try:
        # -- Phase 4: compression (mutates body.messages) -------------------
        compression = await _run_compression(
            body,
            enable_compression=bool(getattr(api_key, "enable_compression", False)),
            service=compression_svc,
        )

        # -- Phase 3 router --------------------------------------------------
        decision = await decide_route(
            body, routing_policy=getattr(api_key, "routing_policy", "balanced")
        )
        enable_cascade = bool(getattr(api_key, "enable_cascade", False))
        routing_kwargs: dict[str, Any] = {
            "messages": [m.model_dump() for m in body.messages],
            **_model_kwargs(body),
        }

        if decision.bypass or not enable_cascade:
            response_dict = await service.acompletion(
                model=decision.dispatched_model,
                messages=[m.model_dump() for m in body.messages],
                stream=False,
                **_model_kwargs(body),
            )
            response_dict = _non_stream_response_to_dict(response_dict)
            result: CascadeResult | None = None
        else:
            runner = CascadeRunner()
            result = await runner.run(
                decision=decision,
                routing_kwargs=routing_kwargs,
                enable_cascade=enable_cascade,
                service=service,
            )
            response_dict = result.response_dict

        usage = response_dict.get("usage") or {}
        input_tokens = usage.get("prompt_tokens")
        output_tokens = usage.get("completion_tokens")
        # Prefer the model name the provider actually returned. If absent,
        # fall back to `result.final_model` (when cascade escalated) so
        # ``cost_total_usd`` is priced against the model we *actually*
        # served — not the cheaper tier-2 one we initially attempted.
        raw_model_used = (
            response_dict.get("model")
            or (result.final_model if result else decision.dispatched_model)
        )
        model_used = str(raw_model_used)

        latency_ms = int((time.perf_counter() - started_at) * 1000)

        await RequestLogger(session).log_request(
            api_key_id=api_key.id,
            client_request_id=client_request_id,
            endpoint="chat.completions",
            model_requested=body.model,
            model_used=model_used,
            provider=infer_provider(model_used),
            status="success",
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            latency_ms=latency_ms,
            request_ip=request_ip,
            user_agent=user_agent,
            routing_tier=result.tier if result else decision.tier,
            routing_reasoning=result.reasoning if result else decision.reasoning,
            cascade_attempted=bool(result and result.cascade_attempted),
            cascade_escalated=bool(result and result.cascade_escalated),
            compression_applied=compression.compression_applied,
            compression_input_tokens_before=compression.tokens_before,
            compression_input_tokens_after=compression.tokens_after,
        )

        # ---- response headers (cache + router + compression) -------------
        response_headers: dict[str, str] = {
            "X-Tokenpilot-Cache": "MISS" if cache_eligible else "BYPASS",
        }
        response_headers.update(_router_headers(decision=decision, result=result))
        response_headers.update(
            _compression_headers(compression, served_model=model_used)
        )

        # ---- cache populate (BackgroundTask) ------------------------------
        background = None
        if cache_eligible and cache_body is not None:
            background = BackgroundTask(
                _make_cache_populator(
                    cache=cache,
                    api_key_id=str(api_key.id),
                    body=cache_body,
                    response_dict=response_dict,
                    exact_ttl=api_key.exact_cache_ttl,
                    semantic_ttl=api_key.semantic_cache_ttl,
                )
            )

        return JSONResponse(
            response_dict, headers=response_headers, background=background
        )

    except HTTPException:
        raise
    except Exception as exc:
        log.warning("chat_completion_error", model=body.model, error=str(exc))
        try:
            await RequestLogger(session).log_request(
                api_key_id=api_key.id,
                client_request_id=client_request_id,
                endpoint="chat.completions",
                model_requested=body.model,
                model_used=body.model,
                provider=infer_provider(body.model),
                status="error",
                input_tokens=None,
                output_tokens=None,
                latency_ms=int((time.perf_counter() - started_at) * 1000),
                request_ip=request_ip,
                user_agent=user_agent,
                error_code=type(exc).__name__,
                error_message=str(exc),
                compression_applied=compression.compression_applied,
                compression_input_tokens_before=compression.tokens_before,
                compression_input_tokens_after=compression.tokens_after,
            )
            # Commit NOW: the HTTPException below propagates through the
            # ``get_session`` dependency, whose exception branch rolls the
            # session back — without this commit the error row is lost.
            await session.commit()
        except Exception:
            pass
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Provider error: {exc}",
        ) from exc


# ---------------------------------------------------------------------------
# Streaming path
# ---------------------------------------------------------------------------


async def _stream(
    *,
    body: ChatCompletionRequest,
    api_key,
    service: LiteLLMService,
    compression_svc: CompressionService,
    started_at: float,
    client_request_id: str | None,
    request_ip: str | None,
    user_agent: str | None,
) -> StreamingResponse:
    # Phase 4: compress the body BEFORE we even build RequestStats so the
    # background logger sees consistent token counts. ``body.messages`` is
    # mutated in-place; the stream generator reads from it later.
    compression = await _run_compression(
        body,
        enable_compression=bool(getattr(api_key, "enable_compression", False)),
        service=compression_svc,
    )

    stats = RequestStats(
        api_key_id=api_key.id,
        client_request_id=client_request_id,
        endpoint="chat.completions",
        model_requested=body.model,
        model_used=body.model,
        provider=infer_provider(body.model),
        started_at=started_at,
        request_ip=request_ip,
        user_agent=user_agent,
    )
    completion_id = make_chunk_id()

    async def event_source() -> AsyncIterator[str]:
        try:
            stream_or_response = await service.acompletion(
                model=body.model,
                messages=[m.model_dump() for m in body.messages],
                stream=True,
                **_model_kwargs(body),
            )
        except asyncio.CancelledError:
            stats.status = "error"
            stats.error_code = "CancelledError"
            stats.error_message = "client disconnected before stream started"
            raise
        except Exception as exc:
            stats.status = "error"
            stats.error_code = type(exc).__name__
            stats.error_message = str(exc)
            yield (
                f"data: {_sse_json({'error': {'message': str(exc)}})}\n\n"
                "data: [DONE]\n\n"
            )
            return

        if hasattr(stream_or_response, "__aiter__"):
            try:
                async for chunk in stream_or_response:
                    stats.chunks.append(chunk)
                    payload = chunk_to_stream_dict(
                        chunk, completion_id=completion_id, model=body.model
                    )
                    yield f"data: {_sse_json(payload)}\n\n"
                stats.status = "success"
            except asyncio.CancelledError:
                stats.status = "error"
                stats.error_code = "CancelledError"
                stats.error_message = "client disconnected mid-stream"
                raise
            except Exception as exc:
                stats.status = "error"
                stats.error_code = type(exc).__name__
                stats.error_message = str(exc)
                yield (
                    f"data: {_sse_json({'error': {'message': str(exc)}})}\n\n"
                    "data: [DONE]\n\n"
                )
                return
            yield "data: [DONE]\n\n"
        else:
            chunk = stream_or_response
            stats.chunks.append(chunk)
            payload = chunk_to_stream_dict(
                chunk, completion_id=completion_id, model=body.model
            )
            yield f"data: {_sse_json(payload)}\n\n"
            yield "data: [DONE]\n\n"
            stats.status = "success"

    async def log_after() -> None:
        in_t, out_t = accumulate_usage(stats.chunks)
        if stats.input_tokens is None:
            stats.input_tokens = in_t
        if stats.output_tokens is None:
            stats.output_tokens = out_t
        stats.finalize_latency()
        try:
            await log_request_stats(
                stats,
                compression_applied=compression.compression_applied,
                compression_input_tokens_before=compression.tokens_before,
                compression_input_tokens_after=compression.tokens_after,
            )
        except Exception as exc:  # pragma: no cover - log only
            log.warning("background_log_failure", error=str(exc))

    return StreamingResponse(
        event_source(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
            "X-Tokenpilot-Cache": "BYPASS",
            **{
                k: v
                for k, v in _compression_headers(
                    compression, served_model=body.model
                ).items()
            },
        },
        background=BackgroundTask(log_after),
    )
