"""Unit tests for ``app.services.compression_service`` (no DB).

Covers:

- ``_compress_str``: pleonasm stripping, whitespace collapse, punctuation
  trim, idempotence, empty/no-op.
- ``_compress_messages``: structured content (list / dict) is preserved
  untouched.
- ``_trim_history_against_budget``: protected system + final-user
  preservation, ``min_keep`` floor, single-message no-op.
- ``CompressionService.compress``: feature-off / key-off bypass,
  empty-messages no-op, deterministic applied=True path, structured
  content retained end-to-end, ``CompressionResult`` shape.
- Token-count failure path returns the conservative fallback
  (``len(text)//4``) rather than raising.
"""
from __future__ import annotations

from typing import Any
from unittest.mock import patch

import pytest

from app.core.compression_config import CompressionConfig
from app.schemas.chat import ChatMessage
from app.services.compression_service import (
    CompressionResult,
    CompressionService,
    _compress_messages,
    _compress_str,
    _protected_indices,
    _trim_history_against_budget,
)

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


def _make_config(**overrides: Any) -> CompressionConfig:
    """Build a :class:`CompressionConfig` with all features on by default."""
    raw: dict[str, Any] = {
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


# ---------------------------------------------------------------------------
# _compress_str
# ---------------------------------------------------------------------------


def test_compress_str_strips_pleonasms():
    out = _compress_str(
        "In order to reduce the noise, we should in the event that it grows."
    )
    assert "in order to" not in out.lower()
    assert "to reduce" in out


def test_compress_str_collapses_whitespace():
    assert _compress_str("foo    bar\n\n\nbaz") == "foo bar\nbaz"


def test_compress_str_trims_punctuation_spacing():
    assert _compress_str("Hello ,  world !") == "Hello, world!"


def test_compress_str_strips_outer_whitespace():
    assert _compress_str("  hello world  ") == "hello world"


def test_compress_str_is_idempotent():
    once = _compress_str("Please in order to do this carefully.")
    twice = _compress_str(once)
    assert once == twice


def test_compress_str_handles_empty_and_short():
    assert _compress_str("") == ""
    # Single-letter content survives unchanged apart from padding strip.
    a = _compress_str("hi  there")
    assert a == "hi there"


def test_compress_str_preserves_semantics():
    # No pleonasm / whitespace / punct issue — output equals input trimmed.
    text = "Hello, world! This is fine."
    assert _compress_str(text) == text


# ---------------------------------------------------------------------------
# _compress_messages
# ---------------------------------------------------------------------------


def test_compress_messages_handles_string_change():
    msgs = [
        ChatMessage(role="user", content="In order to do this, " * 50),
    ]
    out, any_change = _compress_messages(msgs, _compress_str)
    assert any_change is True
    assert out[0].content != msgs[0].content
    # ``in order to`` -- did not have to appear before ``to`` swap.
    assert "to do this" in out[0].content


def test_compress_messages_preserves_structured_content():
    """Tool-call style content (list of parts) is left untouched."""
    msgs = [
        ChatMessage(
            role="assistant",
            content=[{"type": "text", "text": "hi"}, {"type": "tool_use", "name": "x"}],
        ),
    ]
    out, any_change = _compress_messages(msgs, _compress_str)
    assert any_change is False
    assert out[0].content == msgs[0].content


def test_compress_messages_preserves_role_and_keeps_intact_strings():
    msgs = [
        ChatMessage(role="system", content="You are a helpful assistant."),
        ChatMessage(role="user", content="Plain message"),
    ]
    out, any_change = _compress_messages(msgs, _compress_str)
    # ``You are a helpful assistant.`` is already minimal — the str is left
    # identical after text-level reductions.
    assert out[0].role == "system"
    assert out[1].content == "Plain message"
    # Sanity: no crash on already-minimal content.
    assert any_change is False


def test_compress_messages_carries_unrelated_fields():
    msgs = [
        ChatMessage(role="user", content="hi", name="alice"),
    ]
    out, _ = _compress_messages(msgs, _compress_str)
    assert out[0].name == "alice"


# ---------------------------------------------------------------------------
# Protected indices / history trimming
# ---------------------------------------------------------------------------


def test_protected_indices_includes_system_only():
    msgs = [
        ChatMessage(role="system", content="sys"),
        ChatMessage(role="user", content="u1"),
        ChatMessage(role="assistant", content="a1"),
        ChatMessage(role="user", content="u2"),
    ]
    protected = _protected_indices(
        msgs, preserve_system=True, preserve_final_user=True
    )
    assert 0 in protected  # first system
    assert 3 in protected  # last user


def test_trim_drops_oldest_non_protected():
    msgs = [
        ChatMessage(role="system", content="sys"),
        ChatMessage(role="user", content="u-very-old"),  # droppable
        ChatMessage(role="assistant", content="a1"),
        ChatMessage(role="user", content="u-final"),
    ]
    out, dropped = _trim_history_against_budget(
        msgs,
        max_tokens=1,  # force trim on first iteration
        min_keep=2,
        preserve_system=True,
        preserve_final_user=True,
    )
    assert dropped is True
    # We should be left with system + u-final at minimum.
    roles = [m.role for m in out]
    assert "system" in roles
    assert any(m.content == "u-final" for m in out)
    assert not any(m.content == "u-very-old" for m in out)


def test_trim_respects_min_keep_floor():
    msgs = [
        ChatMessage(role="system", content="sys"),
        ChatMessage(role="user", content="u1"),
    ]
    out, dropped = _trim_history_against_budget(
        msgs,
        max_tokens=1,
        min_keep=2,
        preserve_system=True,
        preserve_final_user=True,
    )
    # ``min_keep=2`` is the floor — even though max_tokens=1 trips immediately
    # and we have a droppable message, we cannot drop because we are at
    # the floor already.
    assert dropped is False
    assert len(out) == 2


def test_trim_with_single_message_is_noop():
    msgs = [ChatMessage(role="user", content="hi")]
    out, dropped = _trim_history_against_budget(
        msgs,
        max_tokens=0,
        min_keep=1,
        preserve_system=True,
        preserve_final_user=True,
    )
    assert dropped is False
    assert out == msgs


def test_trim_zero_max_tokens_disables():
    msgs = [
        ChatMessage(role="user", content="drop me"),
        ChatMessage(role="user", content="keep me"),
    ]
    out, dropped = _trim_history_against_budget(
        msgs,
        max_tokens=0,
        min_keep=1,
        preserve_system=True,
        preserve_final_user=True,
    )
    assert dropped is False
    assert out == msgs


# ---------------------------------------------------------------------------
# Token counting — failure fallback
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_count_tokens_returns_fallback_on_failure():
    """When LiteLLM raises, the counter returns ``max(1, len(text)//4)``.

    Tested at the service level so we don't actually need to await
    ``litellm.token_counter``. We pass a long string and force the
    counter to raise inside the wait_for.
    """
    from app.services import compression_service as svc_mod

    long_text = "x" * 100
    msg = ChatMessage(role="user", content=long_text)

    async def _boom(model: str, text: str) -> int:
        raise RuntimeError("simulated counter crash")

    with patch.object(svc_mod.litellm, "token_counter", side_effect=_boom):
        out = await svc_mod._count_tokens(
            [msg], model="gpt-3.5-turbo", timeout=1.0
        )
    assert out == 25  # len(text)//4


@pytest.mark.asyncio
async def test_count_tokens_returns_value_on_success():
    from app.services import compression_service as svc_mod

    msg = ChatMessage(role="user", content="hello world")

    with patch.object(
        svc_mod.litellm, "token_counter", return_value=42
    ) as patched:
        out = await svc_mod._count_tokens(
            [msg], model="gpt-3.5-turbo", timeout=1.0
        )
    assert out == 42
    _ = patched  # silence unused


# ---------------------------------------------------------------------------
# CompressionService.compress integration
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_service_bypass_when_feature_off():
    cfg = _make_config(enabled=False)
    svc = CompressionService(config=cfg)
    msgs = [ChatMessage(role="user", content="In order to do this carefully.")]
    out, result = await svc.compress(msgs, enable_compression=True)
    # No mutation on bypass.
    assert out == msgs
    assert result.compression_applied is False


@pytest.mark.asyncio
async def test_service_bypass_when_key_off():
    cfg = _make_config(enabled=True)
    svc = CompressionService(config=cfg)
    msgs = [ChatMessage(role="user", content="In order to do this carefully.")]
    out, result = await svc.compress(msgs, enable_compression=False)
    assert out == msgs
    assert result.compression_applied is False


@pytest.mark.asyncio
async def test_service_applies_on_long_pleonastic_prompt():
    """End-to-end: pleonasm strip + token counts populated."""

    cfg = _make_config(enabled=True)
    svc = CompressionService(config=cfg)

    msg_txt = "In order to do this carefully. " * 200
    msgs = [ChatMessage(role="user", content=msg_txt)]

    async def _counter(model: str, text: str) -> int:
        # Pretend LiteLLM is consistent: ``len // 4``.
        return max(1, len(text) // 4)

    with patch("app.services.compression_service.litellm.token_counter", _counter):
        out, result = await svc.compress(msgs, enable_compression=True)

    assert result.compression_applied is True
    assert result.tokens_before > result.tokens_after
    # Pleonasm stripped from the actual output.
    assert "in order to" not in out[0].content.lower()


@pytest.mark.asyncio
async def test_service_preserves_structured_content_end_to_end():
    cfg = _make_config(enabled=True)
    svc = CompressionService(config=cfg)
    msgs = [
        ChatMessage(
            role="user",
            content=[
                {"type": "text", "text": "In order to help me, " * 100},
                {"type": "image_url", "image_url": "https://example.com/x.png"},
            ],
        ),
    ]

    # IMPORTANT: we patch the service's litellm import directly so the
    # counter succeeds for the bypass branch. The structured content is
    # preserved verbatim because ``compress_messages`` only touches
    # string contents.
    with patch(
        "app.services.compression_service.litellm.token_counter",
        return_value=50,
    ):
        out, result = await svc.compress(msgs, enable_compression=True)

    assert out == msgs  # structured content passed through
    # No string content -> no text-level compression.
    assert result.compression_applied is False


@pytest.mark.asyncio
async def test_service_empty_messages_returns_zero_result():
    svc = CompressionService(config=_make_config())
    out, result = await svc.compress([], enable_compression=True)
    assert out == []
    assert result == CompressionResult(False, 0, 0)
    assert result.tokens_after == 0


@pytest.mark.asyncio
async def test_service_no_op_when_already_minimal():
    svc = CompressionService(config=_make_config())
    msgs = [ChatMessage(role="user", content="Hi.")]

    async def _counter(model: str, text: str) -> int:
        return 1

    with patch("app.services.compression_service.litellm.token_counter", _counter):
        out, result = await svc.compress(msgs, enable_compression=True)

    assert out == msgs
    assert result.compression_applied is False
    assert result.tokens_before == 1
    assert result.tokens_after == 1
