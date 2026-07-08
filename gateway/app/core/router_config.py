"""Router-specific settings loaded from the ``router`` YAML section.

Mirrors :mod:`app.core.cache_config` — keeps the cache and router knobs in
dedicated modules so ``app.core.config`` stays focused on app-level concerns.
"""
from __future__ import annotations

from functools import lru_cache
from typing import Any

from app.core.config import get_settings


class RouterConfig:
    """Strongly-typed view over ``settings.yaml['router']``.

    Honoured feature flag: ``features.router`` must be true. ``RouterConfig.enabled``
    returns False if either the master switch is off or the YAML ``enabled`` is
    off. We don't have an env override here — the feature flag already does it.
    """

    def __init__(self, raw: dict[str, Any]) -> None:
        self._raw = raw

    # -- feature gate -------------------------------------------------------

    @property
    def enabled(self) -> bool:
        if not bool(self._raw.get("enabled", True)):
            return False
        return bool(get_settings().features.get("router", False))

    # -- token-tier thresholds ---------------------------------------------

    @property
    def token_count_model(self) -> str:
        return str(self._raw.get("token_count_model", "gpt-3.5-turbo"))

    @property
    def cheap_max_tokens(self) -> int:
        return int(self._tiers.get("cheap_max_tokens", 256))

    @property
    def mid_max_tokens(self) -> int:
        return int(self._tiers.get("mid_max_tokens", 2048))

    @property
    def token_counter_timeout_seconds(self) -> float:
        return float(self._raw.get("token_counter_timeout_seconds", 2.0))

    # -- policy matrices ---------------------------------------------------

    def model_for(self, policy: str, tier: int) -> str | None:
        """Return the dispatched model for ``(policy, tier)`` or ``None``.

        YAML parses unquoted integer keys as ``int`` (e.g. ``1: gpt-4o-mini``
        becomes ``{1: "gpt-4o-mini"}``). We try both ``int`` and ``str`` keys
        so the lookup is robust to users quoting tier numbers in YAML.
        """
        policies: dict[str, Any] = self._raw.get("policies", {})
        policy_map = policies.get(policy)
        if not isinstance(policy_map, dict):
            return None
        # Prefer the int form (YAML default), then fall back to the str form.
        return policy_map.get(tier) or policy_map.get(str(tier))

    def policy_is_supported(self, policy: str) -> bool:
        return policy in self._raw.get("policies", {})

    # -- internals ----------------------------------------------------------

    @property
    def _tiers(self) -> dict[str, Any]:
        tiers = self._raw.get("tiers", {})
        return tiers if isinstance(tiers, dict) else {}


@lru_cache(maxsize=1)
def get_router_config() -> RouterConfig:
    """Return the cached :class:`RouterConfig` derived from current settings."""
    return RouterConfig(get_settings().yaml.get("router", {}))
