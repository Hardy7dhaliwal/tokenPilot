"""Thin async wrapper around the LiteLLM SDK.

LiteLLM ships a native ``acompletion`` (async coroutine that returns either a
``ModelResponse`` or an async generator for ``stream=True``). Using it directly
avoids per-chunk thread-pool contention that a hand-rolled sync→async wrapper
would introduce.

Global LiteLLM toggles are applied once at module import time.
"""
from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

import litellm

from app.core.config import get_settings

_settings = get_settings()

litellm.drop_params = _settings.app.litellm_drop_params
litellm.request_timeout = _settings.app.litellm_request_timeout
litellm.set_verbose = False


class LiteLLMService:
    """Minimal async shim over :mod:`litellm`."""

    async def acompletion(
        self,
        *,
        model: str,
        messages: list[dict[str, Any]] | None = None,
        stream: bool = False,
        **kwargs: Any,
    ):
        """Call ``litellm.acompletion``.

        Parameters
        ----------
        model:
            Model identifier; LiteLLM accepts ``"openai/..."``, ``"anthropic/..."``
            etc.
        messages:
            Standard OpenAI-shaped messages list.
        stream:
            When ``True``, returns an async iterator yielding ``ModelResponse``
            chunks; otherwise returns a single ``ModelResponse``.
        kwargs:
            Forwarded verbatim to ``litellm.acompletion``.
        """
        # ``stream_options`` ensures the SDK sends usage on the final chunk.
        if stream and "stream_options" not in kwargs:
            try:
                from litellm.types.utils import StreamingChoices  # noqa: F401

                kwargs["stream_options"] = {"include_usage": True}
            except Exception:
                # If the streaming-options type isn't importable in this LiteLLM
                # version, fall back to kwargs-only and sniff usage downstream.
                pass

        return await litellm.acompletion(
            model=model,
            messages=messages or [],
            stream=stream,
            **kwargs,
        )

    async def aembedding(
        self,
        *,
        model: str,
        input: list[str],
        encoding_format: str = "float",
        user: str | None = None,
        **kwargs: Any,
    ):
        """Call :func:`litellm.aembedding` and return the SDK response object."""
        return await litellm.aembedding(
            model=model,
            input=input,
            encoding_format=encoding_format,
            user=user,
            **kwargs,
        )


def get_litellm_service() -> LiteLLMService:
    return LiteLLMService()


__all__ = ["LiteLLMService", "get_litellm_service", "AsyncIterator"]
