"""Provider-identification helpers shared across endpoints."""
from __future__ import annotations

_PROVIDER_FROM_PREFIX = {
    "openai": "openai",
    "anthropic": "anthropic",
    "claude": "anthropic",
    "google": "google",
    "gemini": "google",
    "groq": "groq",
    "deepseek": "deepseek",
    "together": "together",
    "ollama": "ollama",
}


def infer_provider(model: str) -> str:
    """Map a model identifier (e.g. ``"openai/gpt-4o-mini"``) to a provider name.

    Falls back to the literal prefix, then ``"unknown"`` when nothing matches.
    """
    if not model:
        return "unknown"
    prefix = model.split("/", 1)[0].lower() if "/" in model else ""
    return _PROVIDER_FROM_PREFIX.get(prefix, prefix or "unknown")


__all__ = ["infer_provider"]
