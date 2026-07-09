"""SSE streaming helpers shared by ``/v1/chat/completions``.

- :func:`make_chunk_id` produces OpenAI-style ``chatcmpl-…`` IDs.
- :func:`chunk_to_stream_dict` converts a LiteLLM ``ModelResponse`` chunk
  into an OpenAI ``chat.completion.chunk`` dict ready for JSON encoding.
- :func:`iter_sse_chunks` yields the SSE byte strings (``"data: {...}\\n\\n"``)
  for each chunk and a final ``"data: [DONE]\\n\\n"`` sentinel.
- :func:`accumulate_usage` extracts final usage from the streaming chunks.
"""
from __future__ import annotations

import json
import secrets
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any

from litellm.types.utils import ModelResponse


def make_chunk_id() -> str:
    """Return a fresh OpenAI-style ``chatcmpl-…`` id."""
    return f"chatcmpl-{secrets.token_hex(12)}"


def attr_or_key(obj: Any, key: str, default: Any = None) -> Any:
    """Read ``key`` from ``obj`` whether it's a dict or an attribute."""
    if obj is None:
        return default
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


def chunk_to_stream_dict(
    chunk: ModelResponse,
    *,
    completion_id: str,
    model: str,
) -> dict[str, Any]:
    """Convert a LiteLLM streaming chunk into a JSON-serialisable dict."""
    raw_created = attr_or_key(chunk, "created", None)
    try:
        created_ts = int(raw_created) if raw_created else int(
            datetime.now(UTC).timestamp()
        )
    except (TypeError, ValueError):
        created_ts = int(datetime.now(UTC).timestamp())

    choices_out: list[dict[str, Any]] = []
    for choice in attr_or_key(chunk, "choices", []) or []:
        delta_obj = attr_or_key(choice, "delta", {}) or {}
        delta: dict[str, Any] = {"role": attr_or_key(delta_obj, "role", "assistant")}
        content = attr_or_key(delta_obj, "content", None)
        if content is not None:
            delta["content"] = content
        tool_calls = attr_or_key(delta_obj, "tool_calls", None)
        if tool_calls:
            delta["tool_calls"] = tool_calls
        choices_out.append(
            {
                "index": attr_or_key(choice, "index", 0) or 0,
                "delta": delta,
                "finish_reason": attr_or_key(choice, "finish_reason", None),
            }
        )

    payload: dict[str, Any] = {
        "id": completion_id,
        "object": "chat.completion.chunk",
        "created": created_ts,
        "model": model,
        "choices": choices_out,
    }

    usage = attr_or_key(chunk, "usage", None)
    if usage is not None and attr_or_key(usage, "total_tokens", 0):
        payload["usage"] = {
            "prompt_tokens": attr_or_key(usage, "prompt_tokens", 0) or 0,
            "completion_tokens": attr_or_key(usage, "completion_tokens", 0) or 0,
            "total_tokens": attr_or_key(usage, "total_tokens", 0) or 0,
        }
    return payload


def accumulate_usage(
    chunks: list[ModelResponse],
) -> tuple[int | None, int | None]:
    """Return ``(input_tokens, output_tokens)`` extracted from a chunk list.

    LiteLLM emits ``usage`` on the final chunk (driven by
    ``stream_options={"include_usage": True}``). When no usage is found, we
    fall back to a coarse heuristic: 1 token ≈ 1 SSE chunk of content.
    """
    last_usage = None
    content_chunks = 0
    for chunk in chunks:
        usage = attr_or_key(chunk, "usage", None)
        if usage is not None and attr_or_key(usage, "total_tokens", 0):
            last_usage = usage
        for choice in attr_or_key(chunk, "choices", []) or []:
            delta = attr_or_key(choice, "delta", {}) or {}
            content = attr_or_key(delta, "content", None)
            if content:
                content_chunks += 1

    if last_usage is not None:
        return (
            attr_or_key(last_usage, "prompt_tokens", 0) or 0,
            attr_or_key(last_usage, "completion_tokens", 0) or 0,
        )

    # Heuristic fallback — better than nothing.
    return None, max(content_chunks, 0) or None


async def iter_sse_chunks(
    stream: AsyncIterator[ModelResponse],
    *,
    completion_id: str,
    model: str,
) -> AsyncIterator[str]:
    """Yield ``data: …\\n\\n`` SSE-formatted strings for each chunk.

    Yields a final ``data: [DONE]\\n\\n`` once the underlying stream ends.
    Exceptions from the underlying stream propagate (the caller decides how
    to surface them — typically as a streamed error chunk).
    """
    async for chunk in stream:
        try:
            payload = chunk_to_stream_dict(
                chunk, completion_id=completion_id, model=model
            )
        except Exception:
            continue
        # Compact separators — OpenAI emits no whitespace in SSE frames.
        yield f"data: {json.dumps(payload, separators=(',', ':'), default=str)}\n\n"
    yield "data: [DONE]\n\n"
