"""Complexity router: tier prompts by token count, dispatch by routing policy.

The router sits between the cache layer and the LiteLLM call. Given an
OpenAI-format :class:`ChatCompletionRequest` and the caller's
``APIKey.routing_policy``, it produces a :class:`RoutingDecision` with the
tier, the dispatched model, and a human-readable reasoning string for the
``Request.routing_reasoning`` column.

Design notes:
- Token counting uses ``litellm.token_counter`` with a cheap tokenizer
  (``gpt-3.5-turbo``) so the call is fast and provider-agnostic.
- Tier thresholds come from ``router.tiers.cheap_max_tokens`` and
  ``mid_max_tokens`` (256 / 2048 by default).
- If the requested model isn't in the pricing table, the router returns
  ``bypass=True`` so the chat endpoint passes through unmodified — this
  keeps ``savings_routing_usd`` math safe.
- If the policy key on the APIKey row is unknown / malformed, we treat it
  as ``balanced`` (Phase 3 MVP, not configurable yet).
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any

import litellm
import structlog

from app.core.pricing import get_price
from app.core.router_config import get_router_config
from app.schemas.chat import ChatCompletionRequest

log = structlog.get_logger(__name__)

# Constants used as a stable, queryable enum-ish set.
_VALID_POLICIES = ("max_savings", "balanced", "max_quality")


@dataclass(slots=True, frozen=True)
class RoutingDecision:
    """Result of a router evaluation. All fields are populated."""

    tier: int                  # 1, 2, or 3 (0 = bypassed)
    policy: str                # one of _VALID_POLICIES (or 'balanced' default)
    requested_model: str       # body.model
    dispatched_model: str      # the model we actually call
    reasoning: str             # deterministic column-friendly string
    bypass: bool = False       # True ⇒ pass through unchanged

    def to_reasoning_string(self) -> str:
        return self.reasoning


# ---------------------------------------------------------------------------
# Token counting
# ---------------------------------------------------------------------------


async def _count_tokens(model: str, messages: list[dict[str, Any]]) -> int | None:
    """Best-effort token count. ``None`` on failure (router falls back fast).

    Runs ``litellm.token_counter`` in a worker thread so a slow tokenizer
    (model load, BPE compilation) can't stall the event loop, and bounds
    the wait so a hung provider init can't block the request.
    """
    cfg = get_router_config()
    try:
        n = await asyncio.wait_for(
            asyncio.to_thread(
                litellm.token_counter, model=model, messages=messages
            ),
            timeout=cfg.token_counter_timeout_seconds,
        )
    except AttributeError:
        # Older LiteLLM without ``token_counter``; degrade gracefully.
        return None
    except Exception as exc:
        log.info("router_token_counter_failed", error=str(exc))
        return None
    try:
        return max(int(n), 0)
    except (TypeError, ValueError):
        return None


def _classify_tier(token_count: int | None) -> int:
    """Bucket the prompt into a 1/2/3 tier based on token count."""
    cfg = get_router_config()
    if token_count is None:
        return 1  # safest default: cheap tier, never escalate by mistake
    if token_count <= cfg.cheap_max_tokens:
        return 1
    if token_count <= cfg.mid_max_tokens:
        return 2
    return 3


def _normalise_policy(policy: str | None) -> str:
    """Clamp unknown/missing values to ``balanced``."""
    if not policy:
        return "balanced"
    if policy in _VALID_POLICIES:
        return policy
    return "balanced"


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------


async def decide_route(
    body: ChatCompletionRequest,
    *,
    routing_policy: str | None,
) -> RoutingDecision:
    """Pick the dispatched model for this request.

    Returns a :class:`RoutingDecision` describing tier, policy, requested and
    dispatched model, and a deterministic ``reasoning`` string suitable for
    the ``Request.routing_reasoning`` column.
    """
    cfg = get_router_config()

    # Bypass: feature off, or streaming (Phase 3 routes only non-stream).
    if not cfg.enabled or body.stream:
        return RoutingDecision(
            tier=0,
            policy=_normalise_policy(routing_policy),
            requested_model=body.model,
            dispatched_model=body.model,
            reasoning=f"tier=0;policy={_normalise_policy(routing_policy)};"
            f"requested={body.model};dispatched={body.model};escalated=0;"
            f"reason=router_disabled_or_stream",
            bypass=True,
        )

    # Bypass: requested model isn't priced — baseline math would be unsafe.
    if get_price(body.model) is None:
        return RoutingDecision(
            tier=0,
            policy=_normalise_policy(routing_policy),
            requested_model=body.model,
            dispatched_model=body.model,
            reasoning=f"tier=0;policy={_normalise_policy(routing_policy)};"
            f"requested={body.model};dispatched={body.model};escalated=0;"
            f"reason=requested_model_not_priced",
            bypass=True,
        )

    policy = _normalise_policy(routing_policy)
    msgs = [m.model_dump() for m in body.messages]
    token_count = await _count_tokens(body.model, msgs)
    tier = _classify_tier(token_count)
    dispatched = cfg.model_for(policy, tier) or body.model
    reasoning = (
        f"tier={tier};policy={policy};"
        f"requested={body.model};dispatched={dispatched};"
        f"escalated=0;tokens={token_count if token_count is not None else '?'}"
    )
    return RoutingDecision(
        tier=tier,
        policy=policy,
        requested_model=body.model,
        dispatched_model=dispatched,
        reasoning=reasoning,
        bypass=False,
    )


__all__ = ["RoutingDecision", "decide_route", "_VALID_POLICIES"]
