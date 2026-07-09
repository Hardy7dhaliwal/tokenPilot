"""Pricing table loader + cost computation.

Reads ``config/pricing.yaml`` once (cached) and provides helpers that the
``RequestLogger`` uses to convert token counts to USD cost.
"""
from __future__ import annotations

import re
from functools import lru_cache
from typing import Any

import yaml

from app.core.config import get_config_dir

# Providers commonly return versioned model names (``gpt-4o-mini-2024-07-18``,
# ``claude-3-5-haiku-20241022``) while the pricing table uses stable aliases.
_DATE_SUFFIX = re.compile(r"-(\d{4}-\d{2}-\d{2}|\d{8})$")


@lru_cache(maxsize=1)
def load_pricing() -> dict[str, dict[str, Any]]:
    """Load the pricing YAML and return the ``models`` sub-dict."""
    pricing_path = get_config_dir() / "pricing.yaml"
    if not pricing_path.exists():
        return {}
    with pricing_path.open("rb") as fh:
        data = yaml.safe_load(fh) or {}
    return data.get("models", {})


def _candidate_names(model: str) -> list[str]:
    """Lookup candidates for ``model``, most specific first.

    Tries the full identifier, the bare name (provider prefix stripped),
    then date-suffix-stripped variants — both bare (``gpt-4o-mini``) and
    with the ``-latest`` alias Anthropic-style tables use.
    """
    candidates = [model]
    bare = model.split("/", 1)[-1]
    if bare != model:
        candidates.append(bare)
    for name in list(candidates):
        stripped = _DATE_SUFFIX.sub("", name)
        if stripped != name:
            candidates.append(stripped)
            candidates.append(f"{stripped}-latest")
    return candidates


def get_price(model: str) -> dict[str, Any] | None:
    """Return the pricing entry for ``model``.

    Handles provider prefixes (``openai/gpt-4o-mini``) and versioned names
    returned by providers (``gpt-4o-mini-2024-07-18``) so cost accounting
    doesn't silently fall back to zero for a priced model.
    """
    pricing = load_pricing()
    for candidate in _candidate_names(model):
        if candidate in pricing:
            return pricing[candidate]
    return None


def compute_cost(
    model: str,
    input_tokens: int | None,
    output_tokens: int | None,
) -> tuple[float, float, float]:
    """Compute ``(cost_input, cost_output, cost_total)`` in USD.

    Returns zeros when the model is not in the pricing table (e.g. local Ollama)
    or when no token counts are available.
    """
    price = get_price(model)
    if not price or (input_tokens is None and output_tokens is None):
        return 0.0, 0.0, 0.0

    in_per_1k = float(price.get("input_per_1k", 0.0))
    out_per_1k = float(price.get("output_per_1k", 0.0))
    cost_in = float(input_tokens or 0) / 1000.0 * in_per_1k
    cost_out = float(output_tokens or 0) / 1000.0 * out_per_1k
    return cost_in, cost_out, cost_in + cost_out
