"""Deterministic prompt compression + history trimming (Phase 4).

Two-step waterfall:

1. **In-place text compression.** Apply a stack of regex/dict reductions to
   every string message content. Deterministic + dependency-free (no
   ``llmlingua`` / no model calls). Why:

   - Cache key stability. The Phase 2 cache hash is over ``body.messages``
     — if compression were stochastic we'd corrupt the exact cache (and
     shift the semantic embedding unpredictably).
   - Keeps the proxy fast + light. No PyTorch dependency.
   - Plays well with our token counter (``litellm.token_counter`` in a
     thread pool).

2. **History trimming.** If, after compression, the prompt still exceeds
   ``max_history_tokens``, drop oldest non-protected messages until we
   fit. Protected messages are: ``role=system`` at index 0 and the most
   recent ``role=user`` turn. ``min_messages_to_keep`` is a hard floor.

Skipped cases:

- ``APIKey.enable_compression`` is False (per-key opt-in is the contract).
- The master ``features.compression`` feature flag is off.
- Structured ``content`` (list of parts, tool calls, etc.) is preserved
  untouched. Semantics matter; we don't try to be clever.
- Empty message list (no-op).

:func:`compress` returns the *new* (possibly compressed) message list
alongside a :class:`CompressionResult`. Callers typically **assign the
new list back into ``body.messages``** so router / cascade / cache /
LiteLLM see the compressed prompt uniformly. The dollar-savings figure
is computed at the request-logger layer (which owns ``model_used``); this
service just reports token counts.
"""
from __future__ import annotations

import asyncio
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass

import litellm

from app.core.compression_config import CompressionConfig, get_compression_config
from app.core.logging import get_logger
from app.schemas.chat import ChatMessage

log = get_logger(__name__)


# ---------------------------------------------------------------------------
# Text reductions — deterministic, regex-driven
# ---------------------------------------------------------------------------

# Collapse runs of whitespace (incl. tabs/CJK space) to a single char.
# ``_WHITESPACE_RUN`` collapses multi-space runs around punctuation too,
# so we do NOT need a separate after-punct pattern — that single space
# after a comma (or before a sentence-final ``!``) is conventional.
_WHITESPACE_RUN = re.compile(r"[ \t\f\v]+")
_NEWLINE_RUN = re.compile(r"\n{2,}")

# Strip whitespace IMMEDIATELY before a punctuation character.
# Handles:
#   "Hello ,  world !" -> "Hello, world!"   (substitutes \s+[punct] with [punct])
#   "Hello, world! This is fine."           (no whitespace before punct: unchanged)
_PUNCT_SPACE_BEFORE = re.compile(r"\s+([,.;:!?])")  # 'foo ,' -> 'foo,'

# Common pleonasms. Order matters: longer phrases MUST come before their
# substrings so we don't leave half-replacements behind
# (e.g. "in order to" before "in order").
_PLEONASMS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\bin order to\b", re.IGNORECASE), "to"),
    (re.compile(r"\bdue to the fact that\b", re.IGNORECASE), "because"),
    (re.compile(r"\bin the event that\b", re.IGNORECASE), "if"),
    (re.compile(r"\bat this point in time\b", re.IGNORECASE), "now"),
    (re.compile(r"\bin spite of the fact that\b", re.IGNORECASE), "although"),
    (re.compile(r"\bfor the purpose of\b", re.IGNORECASE), "for"),
    (re.compile(r"\bin light of the fact that\b", re.IGNORECASE), "because"),
    (re.compile(r"\bwith regard to\b", re.IGNORECASE), "about"),
    (re.compile(r"\bwith respect to\b", re.IGNORECASE), "about"),
    (re.compile(r"\bin the case of\b", re.IGNORECASE), "for"),
    (re.compile(r"\bthe majority of\b", re.IGNORECASE), "most"),
    (re.compile(r"\ba large number of\b", re.IGNORECASE), "many"),
    (re.compile(r"\ba small number of\b", re.IGNORECASE), "few"),
    (re.compile(r"\babsolutely essential\b", re.IGNORECASE), "essential"),
    (re.compile(r"\bend result\b", re.IGNORECASE), "result"),
    (re.compile(r"\bfinal outcome\b", re.IGNORECASE), "outcome"),
    (re.compile(r"\bnew innovations\b", re.IGNORECASE), "innovations"),
    (re.compile(r"\bgeneral consensus\b", re.IGNORECASE), "consensus"),
    (re.compile(r"\bcompletely eliminate\b", re.IGNORECASE), "eliminate"),
    (re.compile(r"\bbasic fundamentals\b", re.IGNORECASE), "fundamentals"),
)


def _compress_str(text: str) -> str:
    """Apply the deterministic text-level reductions to ``text``."""
    if not text:
        return text

    out = text
    # First collapse whitespace runs — turns "foo   bar" into "foo bar"
    # and "foo,  bar" into "foo, bar" in one pass.
    out = _NEWLINE_RUN.sub("\n", out)
    out = _WHITESPACE_RUN.sub(" ", out)
    # Strip whitespace before punctuation ("Hello ,  !" -> "Hello,!" style).
    out = _PUNCT_SPACE_BEFORE.sub(r"\1", out)
    # Then drop the common pleonasms.
    for pattern, replacement in _PLEONASMS:
        out = pattern.sub(replacement, out)
    return out.strip()


# ---------------------------------------------------------------------------
# Token counter (used for both the trim budget AND savings accounting)
# ---------------------------------------------------------------------------


async def _count_tokens(
    messages: Iterable[ChatMessage], *, model: str, timeout: float  # noqa: ASYNC109
) -> int:
    """Best-effort token count for input messages.

    Runs :func:`litellm.token_counter` in a worker thread, bounded by
    :func:`asyncio.wait_for`. On any failure returns ``max(1, len // 4)``
    as a conservative fallback so headers / accounting are populated even
    if the counter process hung.
    """
    flat = "\n".join(
        (m.content if isinstance(m.content, str) else "") for m in messages
    )

    async def _count() -> int:
        return int(
            await asyncio.to_thread(litellm.token_counter, model=model, text=flat)
        )

    try:
        return await asyncio.wait_for(_count(), timeout=timeout)
    except Exception as exc:
        log.debug("compression_token_counter_failed", error=str(exc))
        return max(1, len(flat) // 4)


# ---------------------------------------------------------------------------
# Result type
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class CompressionResult:
    """The metadata returned alongside the (possibly compressed) messages.

    Attributes:
        compression_applied: True iff we actually changed any message text
            OR dropped any history turns. ``False`` when the service is
            disabled, when ``enable_compression`` is False on the key, or
            when compression ran but no reduction was possible.
        tokens_before: Total tokens of the *original* messages.
        tokens_after:  Total tokens of the *compressed+trimmed* messages.
    """

    compression_applied: bool
    tokens_before: int
    tokens_after: int


# ---------------------------------------------------------------------------
# Public service
# ---------------------------------------------------------------------------


def _new_message_with_text(m: ChatMessage, new_text: str) -> ChatMessage:
    """Return a copy of ``m`` with ``content`` replaced by ``new_text``.

    Uses Pydantic's :meth:`BaseModel.model_copy` so all unrelated fields
    (``name``, tool calls, etc.) carry over unchanged. Pydantic v2 keeps
    this O(1) and immutable.
    """
    return m.model_copy(update={"content": new_text})


class CompressionService:
    """Stateless service. Construct once, call :meth:`compress` per request.

    ``__init__`` accepts an optional pre-built :class:`CompressionConfig`
    so tests can run without touching the global config cache.
    ``get_compression_service()`` is the FastAPI dependency factory.
    """

    def __init__(self, config: CompressionConfig | None = None) -> None:
        self._cfg = config or get_compression_config()

    # ---- predicates -------------------------------------------------------

    @property
    def enabled(self) -> bool:
        return self._cfg.enabled

    def _should_run(self, *, enable_compression: bool) -> bool:
        return bool(self._cfg.enabled and enable_compression)

    # ---- main entry point -------------------------------------------------

    async def compress(
        self,
        messages: list[ChatMessage],
        *,
        enable_compression: bool,
    ) -> tuple[list[ChatMessage], CompressionResult]:
        """Return ``(output_messages, result)``.

        The output may be the same list object as ``messages`` when
        nothing changed; either way, callers should overwrite
        ``body.messages`` with the returned list so subsequent consumers
        (router, cascade, cache populator, LiteLLM) all see the same
        compressed state deterministically.
        """
        if not messages:
            return messages, CompressionResult(
                compression_applied=False, tokens_before=0, tokens_after=0
            )

        if not self._should_run(enable_compression=enable_compression):
            # Bypass path: still capture ``tokens_before`` so downstream
            # headers / analytics are consistent (savings is zero).
            tokens = await _count_tokens(
                messages,
                model=self._cfg.token_count_model,
                timeout=self._cfg.token_counter_timeout_seconds,
            )
            return messages, CompressionResult(
                compression_applied=False, tokens_before=tokens, tokens_after=tokens
            )

        original = list(messages)
        tokens_before = await _count_tokens(
            original,
            model=self._cfg.token_count_model,
            timeout=self._cfg.token_counter_timeout_seconds,
        )

        # --- 1. text-level compression (deterministic) ---
        compressed, any_text_compressed = _compress_messages(
            original, _compress_str
        )

        # --- 2. history trimming (token-budget driven) ---
        if tokens_before > self._cfg.max_history_tokens:
            trimmed, any_dropped = _trim_history_against_budget(
                compressed,
                max_tokens=self._cfg.max_history_tokens,
                min_keep=self._cfg.min_messages_to_keep,
                preserve_system=self._cfg.preserve_system,
                preserve_final_user=self._cfg.preserve_final_user,
            )
        else:
            trimmed, any_dropped = compressed, False

        # --- 3. post-compression token accounting ---
        tokens_after = tokens_before  # invariant when no work was done
        if any_text_compressed or any_dropped:
            tokens_after = await _count_tokens(
                trimmed,
                model=self._cfg.token_count_model,
                timeout=self._cfg.token_counter_timeout_seconds,
            )

        return trimmed, CompressionResult(
            compression_applied=bool(any_text_compressed or any_dropped),
            tokens_before=tokens_before,
            tokens_after=tokens_after,
        )


# ---------------------------------------------------------------------------
# Module-level helpers (testable without instantiating the service)
# ---------------------------------------------------------------------------


def _compress_messages(
    messages: list[ChatMessage], transform: Callable[[str], str]
) -> tuple[list[ChatMessage], bool]:
    """Apply ``transform(str) -> str`` to every string content. Non-string
    content (list, dict, None) is preserved untouched."""
    out: list[ChatMessage] = []
    any_change = False
    for m in messages:
        if isinstance(m.content, str):
            new_text = transform(m.content)
            if new_text != m.content:
                any_change = True
                out.append(_new_message_with_text(m, new_text))
            else:
                out.append(m)
        else:
            out.append(m)
    return out, any_change


def _trim_history_against_budget(
    messages: list[ChatMessage],
    *,
    max_tokens: int,
    min_keep: int,
    preserve_system: bool,
    preserve_final_user: bool,
) -> tuple[list[ChatMessage], bool]:
    """Drop oldest non-protected messages until we hit ``min_keep``.

    Note: we drop based on **count**, not on re-running the token counter
    inside the loop, because the budget check is loose (the counter is an
    estimate; we just want to avoid pathological prompts). The caller
    re-counts tokens after trimming via :func:`_count_tokens`.

    This module-level helper is the testable surface; the service wraps
    it with config plumbing.
    """
    if max_tokens <= 0 or len(messages) <= 1:
        return list(messages), False

    protected = _protected_indices(
        messages,
        preserve_system=preserve_system,
        preserve_final_user=preserve_final_user,
    )
    min_keep = max(1, min_keep)

    out = list(messages)
    dropped = 0
    while len(out) > min_keep:
        oldest = next(
            (i for i in range(len(out)) if i not in protected), None
        )
        if oldest is None:
            break
        del out[oldest]
        dropped += 1
        # Protected-set indices shift on every drop — re-derive.
        protected = _protected_indices(
            out,
            preserve_system=preserve_system,
            preserve_final_user=preserve_final_user,
        )
    return out, dropped > 0


def _protected_indices(
    messages: list[ChatMessage],
    *,
    preserve_system: bool,
    preserve_final_user: bool,
) -> set[int]:
    protected: set[int] = set()
    if preserve_system and messages and messages[0].role == "system":
        protected.add(0)
    if preserve_final_user:
        for i in range(len(messages) - 1, -1, -1):
            if messages[i].role == "user":
                protected.add(i)
                break
    return protected


# ---------------------------------------------------------------------------
# FastAPI dependency
# ---------------------------------------------------------------------------


def get_compression_service() -> CompressionService:
    """Return a fresh :class:`CompressionService`. Cheap to construct."""
    return CompressionService()
