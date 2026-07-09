"""Tests for the Phase 4 compression helpers in ``app.api.v1.chat``.

These cover the wiring (cache-bypass / path-attached behaviour), NOT the
underlying service (see ``test_compression_service.py``).

What's tested:

- ``_run_compression`` mutates ``body.messages`` when compression runs,
  leaves it untouched on bypass / empty.
- ``_compression_headers`` includes the four expected keys, with
  correctly-formatted savings USD value when applicable, ``0.000000``
  fallback otherwise.
- Service bypass when ``enable_compression`` is False OR
  ``compression.enabled`` is False.

We use the in-module helpers directly (no FastAPI client); the endpoint
integration has a separate end-to-end test suite that requires Postgres.
"""
from __future__ import annotations

from unittest.mock import patch

import pytest

from app.api.v1.chat import _compression_headers, _run_compression
from app.core.compression_config import CompressionConfig
from app.schemas.chat import ChatCompletionRequest, ChatMessage
from app.services.compression_service import CompressionResult, CompressionService


def _make_config(**overrides) -> CompressionConfig:
    raw = {
        "enabled": True,
        "max_history_tokens": 6000,
        "min_messages_to_keep": 2,
        "preserve_system": True,
        "preserve_final_user": True,
        "token_count_model": "gpt-3.5-turbo",
        "token_counter_timeout_seconds": 2.0,
    }
    raw.update(overrides)
    return CompressionConfig(raw)


def _stub_service(*, applied: bool) -> CompressionService:
    """Build a CompressionService whose ``compress()`` is replaced with a
    noop that just returns the desired result."""
    svc = CompressionService(config=_make_config())

    async def _fake_compress(messages, *, enable_compression):
        # Apply a tiny transformation to demonstrate ``body.messages`` is
        # replaced with the new list.
        new = [
            m.model_copy(update={"content": "compressed"})
            if isinstance(m.content, str)
            else m
            for m in messages
        ]
        return new, CompressionResult(
            compression_applied=applied,
            tokens_before=200,
            tokens_after=160 if applied else 200,
        )

    svc.compress = _fake_compress  # type: ignore[assignment]
    return svc


# ---------------------------------------------------------------------------
# _run_compression
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_run_compression_with_key_off_still_populates_tokens():
    """Even when the key has compression disabled, we still need tokens
    in the headers so downstream math can compare before-vs-after."""
    body = ChatCompletionRequest(
        model="gpt-4o",
        messages=[ChatMessage(role="user", content="hi")],
    )

    def _counter(model: str, text: str) -> int:
        # Sync — chat.py's bypass branch wraps the counter in
        # ``asyncio.to_thread`` which expects a sync callable.
        return 12

    with patch(
        "app.api.v1.chat.get_compression_config", return_value=_make_config()
    ), patch(
        "litellm.token_counter", side_effect=_counter
    ):
        result = await _run_compression(
            body, enable_compression=False, service=_stub_service(applied=False)
        )

    assert result.compression_applied is False
    assert result.tokens_before == 12
    assert result.tokens_after == 12


@pytest.mark.asyncio
async def test_run_compression_mutates_body_messages():
    body = ChatCompletionRequest(
        model="gpt-4o",
        messages=[ChatMessage(role="user", content="original")],
    )
    svc = _stub_service(applied=True)

    with patch(
        "app.api.v1.chat.get_compression_config", return_value=_make_config()
    ):
        # The bypass branch counter path is short-circuited because
        # ``enable_compression=True`` and ``cfg.enabled=True`` -> we go
        # to ``svc.compress(...)`` directly which is already stubbed.
        result = await _run_compression(
            body, enable_compression=True, service=svc
        )

    assert body.messages[0].content == "compressed"
    assert result.compression_applied is True
    assert result.tokens_before == 200
    assert result.tokens_after == 160


@pytest.mark.asyncio
async def test_run_compression_empty_messages_short_circuits():
    body = ChatCompletionRequest(
        model="gpt-4o",
        messages=[],  # type: ignore[list-item]
    )
    svc = _stub_service(applied=False)
    with patch(
        "app.api.v1.chat.get_compression_config", return_value=_make_config()
    ):
        result = await _run_compression(
            body, enable_compression=True, service=svc
        )
    assert result.compression_applied is False
    assert result.tokens_before == 0
    assert result.tokens_after == 0


@pytest.mark.asyncio
async def test_run_compression_bypass_when_feature_disabled():
    body = ChatCompletionRequest(
        model="gpt-4o",
        messages=[ChatMessage(role="user", content="hi")],
    )
    cfg_off = _make_config(enabled=False)
    svc = _stub_service(applied=False)

    def _counter(model: str, text: str) -> int:
        return 5

    with (
        patch("app.api.v1.chat.get_compression_config", return_value=cfg_off),
        patch("litellm.token_counter", side_effect=_counter),
    ):
        result = await _run_compression(
            body, enable_compression=True, service=svc
        )

    assert result.compression_applied is False
    # When feature is disabled, we still want tokens for the header.
    assert result.tokens_before == 5
    assert result.tokens_after == 5


# ---------------------------------------------------------------------------
# _compression_headers
# ---------------------------------------------------------------------------


def test_compression_headers_includes_all_keys_on_applied():
    result = CompressionResult(
        compression_applied=True, tokens_before=100, tokens_after=40
    )
    headers = _compression_headers(result, served_model="gpt-4o")
    assert headers["X-Tokenpilot-Compression-Applied"] == "1"
    assert headers["X-Tokenpilot-Compression-Tokens-Before"] == "100"
    assert headers["X-Tokenpilot-Compression-Tokens-After"] == "40"
    # Savings USD should be a non-zero float.
    val = float(headers["X-Tokenpilot-Compression-Savings-USD"])
    assert val > 0


def test_compression_headers_no_op_zero_everywhere():
    result = CompressionResult(
        compression_applied=False, tokens_before=10, tokens_after=10
    )
    headers = _compression_headers(result, served_model="gpt-4o")
    assert headers["X-Tokenpilot-Compression-Applied"] == "0"
    # Savings = 0 because no tokens were saved (before <= after).
    assert headers["X-Tokenpilot-Compression-Savings-USD"] == "0.000000"


def test_compression_headers_falls_back_when_pricing_unknown():
    result = CompressionResult(
        compression_applied=True, tokens_before=200, tokens_after=50
    )
    headers = _compression_headers(result, served_model="non-existent-model-xyz")
    # The savings USD falls back to 0 (unknown price) but the boolean /
    # token counts remain populated so the test header still tells a story.
    assert headers["X-Tokenpilot-Compression-Savings-USD"] == "0.000000"
    assert headers["X-Tokenpilot-Compression-Applied"] == "1"
