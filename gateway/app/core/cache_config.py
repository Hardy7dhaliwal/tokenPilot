"""Cache-specific settings loaded from the ``cache`` YAML section.

Split out so the settings module stays focused on app-level concerns and to
make the cache knobs easy to find + test.
"""
from __future__ import annotations

from functools import lru_cache
from typing import Any

from app.core.config import get_settings


class CacheConfig:
    """Strongly-typed view over ``settings.yaml['cache']``."""

    def __init__(self, raw: dict[str, Any]) -> None:
        self._raw = raw

    @property
    def enabled(self) -> bool:
        # Honour the top-level ``features.cache`` flag too — either off
        # disables the cache.
        if not bool(self._raw.get("enabled", True)):
            return False
        settings = get_settings()
        if not bool(settings.features.get("cache", False)):
            return False
        return True

    @property
    def redis_url(self) -> str:
        return str(self._raw.get("redis_url", "redis://localhost:6379/0"))

    @property
    def embedding_model(self) -> str:
        return str(
            self._raw.get("embedding_model", "openai/text-embedding-3-small")
        )

    @property
    def exact_default_ttl_seconds(self) -> int:
        return int(self._raw.get("exact_default_ttl_seconds", 86400))

    @property
    def semantic_default_ttl_seconds(self) -> int:
        return int(self._raw.get("semantic_default_ttl_seconds", 3600))

    @property
    def semantic_threshold(self) -> float:
        return float(self._raw.get("semantic_threshold", 0.97))

    @property
    def semantic_max_scan(self) -> int:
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
