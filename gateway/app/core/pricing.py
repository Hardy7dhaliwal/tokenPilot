"""Pricing table loader + cost computation.

Reads ``config/pricing.yaml`` once (cached) and provides helpers that the
``RequestLogger`` uses to convert token counts to USD cost.
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

# ``gateway/app/core/pricing.py`` → parents[3] is the repo root.
PROJECT_ROOT = Path(__file__).resolve().parents[3]
PRICING_PATH = PROJECT_ROOT / "config" / "pricing.yaml"


@lru_cache(maxsize=1)
def load_pricing() -> dict[str, dict[str, Any]]:
    """Load the pricing YAML and return the ``models`` sub-dict."""
    if not PRICING_PATH.exists():
        return {}
    with PRICING_PATH.open("rb") as fh:
        data = yaml.safe_load(fh) or {}
    return data.get("models", {})


def get_price(model: str) -> dict[str, Any] | None:
    """Return the pricing entry for ``model``.

    Looks up both the full identifier (``openai/gpt-4o-mini``) and the
    bare model name (``gpt-4o-mini``) so LiteLLM output works either way.
    """
    pricing = load_pricing()
    if model in pricing:
        return pricing[model]
    bare = model.split("/", 1)[-1]
    if bare in pricing:
        return pricing[bare]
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
