"""Compression-specific settings loaded from the ``compression`` YAML section.

Mirrors :mod:`app.core.cache_config` and :mod:`app.core.router_config` —
keeps each feature's knobs in a dedicated module.

The service is gated by both:

- ``features.compression`` (master switch on the YAML ``features`` map)
- ``compression.enabled`` (per-section toggle, defaults to true)

A per-request opt-in lives on the ``APIKey`` row
(``APIKey.enable_compression``); when False the service is bypassed entirely
regardless of YAML.

Design notes
------------
Compression is **deterministic and dependency-free**: we apply regex/dict
reductions on string message content. No ``torch`` / ``llmlingua`` / etc.
Why:

- Keeps the proxy lightweight + fast (request hot path).
- Avoids a 200 MB+ dependency tree for a non-critical optimisation.
- Lets us ship, observe, and tune later if we want ML-based compression.
- Plays well with Redis cache keys (same input always yields same text).

If a user attempts compression on a structured / multi-modal message
(``content`` is a list of parts rather than a string), we skip compression
on that message and preserve it unchanged. Semantics matter.
"""
from __future__ import annotations

from functools import lru_cache
from typing import Any

from app.core.config import env_override, get_settings, parse_bool


class CompressionConfig:
    """Strongly-typed view over ``settings.yaml['compression']`` + env overrides.

    Env overrides (documented in ``.env.example``) win over YAML:
    ``COMPRESSION_ENABLED``, ``COMPRESSION_MAX_HISTORY_TOKENS``,
    ``COMPRESSION_MIN_MESSAGES_TO_KEEP``, ``COMPRESSION_TOKEN_COUNT_MODEL``,
    ``COMPRESSION_TOKEN_COUNTER_TIMEOUT_SECONDS``.
    """

    def __init__(self, raw: dict[str, Any]) -> None:
        self._raw = raw

    # -- feature gate -------------------------------------------------------

    @property
    def enabled(self) -> bool:
        """True iff both the master ``features.compression`` flag AND the
        per-section ``compression.enabled`` (or ``COMPRESSION_ENABLED``
        env override) are true."""
        env = env_override("COMPRESSION_ENABLED")
        section_on = (
            parse_bool(env) if env is not None else bool(self._raw.get("enabled", True))
        )
        if not section_on:
            return False
        return bool(get_settings().features.get("compression", False))

    # -- tuning knobs -------------------------------------------------------

    @property
    def max_history_tokens(self) -> int:
        """Hard ceiling on input tokens after trim. If the (compressed)
        messages still exceed this we drop oldest non-system / non-final-user
        messages until we fit."""
        env = env_override("COMPRESSION_MAX_HISTORY_TOKENS")
        if env is not None:
            return int(env)
        return int(self._raw.get("max_history_tokens", 6000))

    @property
    def min_messages_to_keep(self) -> int:
        """Never trim below this many messages (safety net so we always
        preserve at least a system + a final user turn)."""
        env = env_override("COMPRESSION_MIN_MESSAGES_TO_KEEP")
        if env is not None:
            return int(env)
        return int(self._raw.get("min_messages_to_keep", 2))

    @property
    def preserve_system(self) -> bool:
        return bool(self._raw.get("preserve_system", True))

    @property
    def preserve_final_user(self) -> bool:
        return bool(self._raw.get("preserve_final_user", True))

    # -- token accounting --------------------------------------------------

    @property
    def token_count_model(self) -> str:
        """Cheap tokenizer used purely for the input-token accounting on the
        compression delta. Defaults to ``router.token_count_model`` so we
        keep the two counters in sync."""
        env = env_override("COMPRESSION_TOKEN_COUNT_MODEL")
        if env is not None:
            return env
        router_tcm = get_settings().yaml.get("router", {}).get(
            "token_count_model", "gpt-3.5-turbo"
        )
        return str(self._raw.get("token_count_model", router_tcm))

    @property
    def token_counter_timeout_seconds(self) -> float:
        env = env_override("COMPRESSION_TOKEN_COUNTER_TIMEOUT_SECONDS")
        if env is not None:
            return float(env)
        return float(self._raw.get("token_counter_timeout_seconds", 2.0))


@lru_cache(maxsize=1)
def get_compression_config() -> CompressionConfig:
    """Return the cached :class:`CompressionConfig` derived from current settings."""
    return CompressionConfig(get_settings().yaml.get("compression", {}))
