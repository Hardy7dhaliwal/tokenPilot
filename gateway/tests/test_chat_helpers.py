"""Unit tests for ``app.api.v1.chat`` helpers (no DB, no LiteLLM).

Pins the ``_model_kwargs`` pass-through contract: every OpenAI param the
client sets — including ``extra="allow"`` fields like ``tools`` and
``response_format`` — must reach LiteLLM, while ``model`` / ``messages`` /
``stream`` are handled explicitly by the endpoint and must NOT leak into
the kwargs (they'd collide with the explicit arguments).
"""
from __future__ import annotations

from app.api.v1.chat import _model_kwargs
from app.schemas.chat import ChatCompletionRequest

_TOOLS = [{"type": "function", "function": {"name": "get_weather", "parameters": {}}}]


def _body(**extra) -> ChatCompletionRequest:
    return ChatCompletionRequest.model_validate(
        {
            "model": "gpt-4o-mini",
            "messages": [{"role": "user", "content": "hi"}],
            **extra,
        }
    )


def test_model_kwargs_forwards_tool_calling_fields():
    body = _body(
        tools=_TOOLS,
        tool_choice="auto",
        response_format={"type": "json_object"},
    )
    kwargs = _model_kwargs(body)
    assert kwargs["tools"] == _TOOLS
    assert kwargs["tool_choice"] == "auto"
    assert kwargs["response_format"] == {"type": "json_object"}


def test_model_kwargs_forwards_declared_optional_fields():
    body = _body(
        temperature=0.2,
        top_p=0.9,
        max_tokens=128,
        stop=["\n"],
        presence_penalty=0.5,
        frequency_penalty=-0.5,
        seed=7,
        user="alice",
    )
    kwargs = _model_kwargs(body)
    assert kwargs["temperature"] == 0.2
    assert kwargs["top_p"] == 0.9
    assert kwargs["max_tokens"] == 128
    assert kwargs["stop"] == ["\n"]
    assert kwargs["presence_penalty"] == 0.5
    assert kwargs["frequency_penalty"] == -0.5
    assert kwargs["seed"] == 7
    assert kwargs["user"] == "alice"


def test_model_kwargs_never_leaks_explicit_fields():
    body = _body(stream=True, tools=_TOOLS)
    kwargs = _model_kwargs(body)
    assert "model" not in kwargs
    assert "messages" not in kwargs
    assert "stream" not in kwargs


def test_model_kwargs_drops_unset_none_fields():
    kwargs = _model_kwargs(_body())
    assert "temperature" not in kwargs
    assert "tools" not in kwargs
    assert "stop" not in kwargs
