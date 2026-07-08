"""Unit tests for the streaming helpers (no DB).

Async test behaviour here is driven by ``asyncio_mode = "auto"`` in
``pyproject.toml`` — individual async tests get the asyncio marker
implicitly, so we don't need a module-level ``pytestmark``.
"""
from __future__ import annotations

import json

from app.utils.streaming import (
    accumulate_usage,
    chunk_to_stream_dict,
    iter_sse_chunks,
)

# --- Synchronous tests (no asyncio marker) ----------------------------------


def test_chunk_to_stream_dict_handles_role_only():
    chunk = _O(
        id="x",
        created=1234567890,
        model="gpt-4o-mini",
        choices=[_O(index=0, delta=_O(role="assistant", content=None), finish_reason=None)],
        usage=None,
    )
    d = chunk_to_stream_dict(chunk, completion_id="chatcmpl-z", model="gpt-4o-mini")
    assert d["object"] == "chat.completion.chunk"
    assert d["choices"][0]["delta"]["role"] == "assistant"
    assert "content" not in d["choices"][0]["delta"]


def test_chunk_to_stream_dict_handles_content():
    chunk = _O(
        id="x",
        created=1234567890,
        model="gpt-4o-mini",
        choices=[_O(index=0, delta=_O(role="assistant", content="hi"), finish_reason=None)],
    )
    d = chunk_to_stream_dict(chunk, completion_id="chatcmpl-z", model="gpt-4o-mini")
    assert d["choices"][0]["delta"]["content"] == "hi"


def test_chunk_to_stream_dict_includes_usage_when_present():
    chunk = _O(
        id="x",
        created=1234567890,
        model="gpt-4o-mini",
        choices=[],
        usage=_O(prompt_tokens=10, completion_tokens=5, total_tokens=15),
    )
    d = chunk_to_stream_dict(chunk, completion_id="chatcmpl-z", model="gpt-4o-mini")
    assert d["usage"]["prompt_tokens"] == 10
    assert d["usage"]["total_tokens"] == 15


# --- Async tests (asyncio marker applied via auto mode) ---------------------


async def test_iter_sse_chunks_emits_done():
    async def gen():
        yield _O(
            id="x",
            created=1,
            model="gpt-4o-mini",
            choices=[_O(index=0, delta=_O(role="assistant", content="hi"), finish_reason=None)],
        )

    out = []
    async for line in iter_sse_chunks(gen(), completion_id="cid", model="gpt-4o-mini"):
        out.append(line)
    assert out[-1] == "data: [DONE]\n\n"
    assert out[0].startswith("data: ")
    parsed = json.loads(_drain_sse(out[0]))
    assert parsed["choices"][0]["delta"]["content"] == "hi"


async def test_iter_sse_chunks_does_not_crash_on_malformed_chunks():
    """A missing-field chunk must be skipped, not raise. Valid chunks survive."""
    async def gen():
        yield _O(model="gpt-4o-mini", choices=None, usage=None)  # missing 'created'
        yield _O(
            created=1,
            model="gpt-4o-mini",
            choices=[_O(index=0, delta=_O(role="assistant", content="ok"), finish_reason=None)],
        )

    lines: list[str] = []
    async for line in iter_sse_chunks(gen(), completion_id="cid", model="gpt-4o-mini"):
        lines.append(line)

    assert lines[-1] == "data: [DONE]\n\n"

    # The malformed chunk yields a payload with empty choices (still JSON-valid);
    # the well-formed chunk yields the content we care about. We assert that the
    # second one's content made it to the wire, and that the iteration didn't crash.
    contents: list[str] = []
    for line in lines[:-1]:
        parsed = json.loads(_drain_sse(line))
        if parsed.get("choices"):
            contents.append(parsed["choices"][0]["delta"].get("content", "") or "")
    assert contents == ["ok"]


async def test_accumulate_usage_picks_up_final_chunk():
    chunks = [
        _O(
            id="x",
            created=1,
            model="gpt-4o-mini",
            choices=[_O(index=0, delta=_O(role="assistant", content="Hello"), finish_reason=None)],
        ),
        _O(
            id="x",
            created=1,
            model="gpt-4o-mini",
            choices=[_O(index=0, delta=_O(role=None, content=" world"), finish_reason="stop")],
            usage=_O(prompt_tokens=3, completion_tokens=2, total_tokens=5),
        ),
    ]
    in_t, out_t = accumulate_usage(chunks)
    assert in_t == 3
    assert out_t == 2


async def test_accumulate_usage_falls_back_to_chunks():
    chunks = [
        _O(
            id="x",
            created=1,
            model="gpt-4o-mini",
            choices=[_O(index=0, delta=_O(role="assistant", content="Hello"), finish_reason=None)],
        ),
        _O(
            id="x",
            created=1,
            model="gpt-4o-mini",
            choices=[_O(index=0, delta=_O(role=None, content=" world"), finish_reason=None)],
        ),
    ]
    in_t, out_t = accumulate_usage(chunks)
    assert in_t is None
    assert out_t == 2


# --- Helpers (module-level, single-char rstrip dodges ruff B005) ------------


class _O:
    def __init__(self, **kw):
        for k, v in kw.items():
            setattr(self, k, v)

    def get(self, k, default=None):
        return getattr(self, k, default)


def _drain_sse(line: str) -> str:
    """Strip SSE ``data: `` prefix and trailing newlines (single-char safe)."""
    assert line.startswith("data: "), f"unexpected SSE line: {line!r}"
    return line[len("data: "):].rstrip("\n")
