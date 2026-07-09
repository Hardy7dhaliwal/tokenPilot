"""Cache-specific settings loaded from the ``cache`` YAML section.

Split out so the settings module stays focused on app-level concerns and to
make the cache knobs easy to find + test.

Env overrides (documented in ``.env.example``) win over YAML:
``CACHE_ENABLED``, ``REDIS_URL``, ``CACHE_EMBEDDING_MODEL``,
``CACHE_EXACT_DEFAULT_TTL_SECONDS``, ``CACHE_SEMANTIC_DEFAULT_TTL_SECONDS``,
``CACHE_SEMANTIC_THRESHOLD``, ``CACHE_SEMANTIC_MAX_SCAN``.
"""
from __future__ import annotations

from functools import lru_cache
from typing import Any

from app.core.config import env_override, get_settings, parse_bool


class CacheConfig:
    """Strongly-typed view over ``settings.yaml['cache']`` + env overrides."""

    def __init__(self, raw: dict[str, Any]) -> None:
        self._raw = raw

    @property
    def enabled(self) -> bool:
        # Honour the top-level ``features.cache`` flag too — either off
        # disables the cache. ``CACHE_ENABLED`` overrides the YAML section
        # toggle (but not the master feature flag).
        env = env_override("CACHE_ENABLED")
        section_on = (
            parse_bool(env) if env is not None else bool(self._raw.get("enabled", True))
        )
        if not section_on:
            return False
        settings = get_settings()
        return bool(settings.features.get("cache", False))

    @property
    def redis_url(self) -> str:
        return env_override("REDIS_URL") or str(
            self._raw.get("redis_url", "redis://localhost:6379/0")
        )

    @property
    def embedding_model(self) -> str:
        return env_override("CACHE_EMBEDDING_MODEL") or str(
            self._raw.get("embedding_model", "openai/text-embedding-3-small")
        )

    @property
    def exact_default_ttl_seconds(self) -> int:
        env = env_override("CACHE_EXACT_DEFAULT_TTL_SECONDS")
        if env is not None:
            return int(env)
        return int(self._raw.get("exact_default_ttl_seconds", 86400))

    @property
    def semantic_default_ttl_seconds(self) -> int:
        env = env_override("CACHE_SEMANTIC_DEFAULT_TTL_SECONDS")
        if env is not None:
            return int(env)
        return int(self._raw.get("semantic_default_ttl_seconds", 3600))

    @property
    def semantic_threshold(self) -> float:
        env = env_override("CACHE_SEMANTIC_THRESHOLD")
        if env is not None:
            return float(env)
        return float(self._raw.get("semantic_threshold", 0.97))

    @property
    def semantic_max_scan(self) -> int:
        env = env_override("CACHE_SEMANTIC_MAX_SCAN")
        if env is not None:
            return int(env)
        return int(self._raw.get("semantic_max_scan", 500))

    @property
    def semantic_max_input_chars(self) -> int:
        return int(self._raw.get("semantic_max_input_chars", 8000))

    @property
    def embedding_timeout_seconds(self) -> float:
        return float(self._raw.get("embedding_timeout_seconds", 10.0))


@lru_cache(maxsize=1)
def get_cache_config() -> CacheConfig:
    """Return the cached :class:`CacheConfig` derived from current settings."""
    return CacheConfig(get_settings().yaml.get("cache", {}))
