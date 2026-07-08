"""Cascade runner: try the dispatched model, escalate to higher tiers on signals.

Design (Phase 3 MVP):

- Try :attr:`RoutingDecision.dispatched_model` first. If it returns a
  successful response (non-empty content, ``finish_reason`` not in
  ``{"length", "content_filter"}``), return it.
- If the call raises a hard-failure exception (allowlisted by type) OR
  returns a soft-fail response, escalate to the next-higher tier in the
  same policy and retry. We max out at policy tier 3 — once we've tried all
  available tiers we return the LAST response we got (no extra 4th call).
- ``enable_cascade=False`` short-circuits to a single shot on the
  dispatched model.

This module owns the cost-savings implication of cascade: the chat endpoint
passes ``dispatched_model`` to :func:`compute_cost`, so the baseline-vs-total
delta lands in ``savings_routing_usd`` automatically.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Any

import structlog

from app.core.router_config import get_router_config
from app.services.complexity_router import RoutingDecision

log = structlog.get_logger(__name__)


@dataclass(slots=True, frozen=True)
class CascadeResult:
    """Outcome of a single non-stream LiteLLM call plus possible escalations."""

    response_dict: dict[str, Any]
    tier: int                   # tier of the model that ultimately produced ``response_dict``
    final_model: str            # the model that produced ``response_dict``
    cascade_attempted: bool     # True if we tried ≥ 2 models
    cascade_escalated: bool     # True if we swapped off the original decision
    reasoning: str = field(default="")


# ---------------------------------------------------------------------------
# Hard-failure allowlist
# ---------------------------------------------------------------------------


# Single ``isinstance`` check against an explicit allowlist is more reliable
# across LiteLLM/Anthropic/OpenAI version drift than string-matching the
# exception class name. Any subclass of these types counts as a hard trigger.
_HARD_FAILURE_TYPES: tuple[type[BaseException], ...] = (
    TimeoutError,
    ConnectionError,
    asyncio.TimeoutError,
)


# ---------------------------------------------------------------------------
# Trigger detection
# ---------------------------------------------------------------------------


# OpenAI's documented non-success finish_reasons. Treating ``content_filter``
# as a soft-fail trigger is intentional: returning a filtered answer is
# equivalent to "try a different model" from a UX standpoint.
_SOFT_FINISH_REASONS = frozenset({"length", "content_filter"})


def _is_soft_failure(response_dict: dict[str, Any]) -> bool:
    """True when the response is structurally OK but not actually useful."""
    if not response_dict:
        return True
    if not response_dict.get("choices"):
        return True
    first_choice = response_dict["choices"][0] if response_dict["choices"] else {}
    if (first_choice.get("finish_reason") or "") in _SOFT_FINISH_REASONS:
        return True
    msg = (((first_choice or {}).get("message") or {}) or {})
    content = msg.get("content")
    if content is None or (isinstance(content, str) and not content.strip()):
        return True
    return False


def _is_hard_failure(exc: BaseException) -> bool:
    """True when LiteLLM raised something we should escalate from."""
    return isinstance(exc, _HARD_FAILURE_TYPES) or _matches_hard_substring(exc)


def _matches_hard_substring(exc: BaseException) -> bool:
    """Name-substring fallback when the allowlist misses a provider error.

    Conservative: only matches documented LiteLLM exception class name
    fragments. Avoid the auth/network false-positive pattern by requiring a
    longer signature word.
    """
    name = type(exc).__name__.lower()
    if not name:
        return False
    return any(
        token in name
        for token in (
            "ratelimit",      # OpenAIRateLimitError, etc.
            "internalserver",  # InternalServerError
        )
    )


# ---------------------------------------------------------------------------
# Public runner
# ---------------------------------------------------------------------------


class CascadeRunner:
    """Run a routed request, with optional tier escalation on signal."""

    async def run(
        self,
        *,
        decision: RoutingDecision,
        routing_kwargs: dict[str, Any],
        enable_cascade: bool,
        service: Any,
    ) -> CascadeResult:
        cfg = get_router_config()

        # Single-shot if cascade is disabled or the router bypassed.
        if decision.bypass or not enable_cascade:
            response_dict = await _call(
                service, decision.dispatched_model, routing_kwargs
            )
            return CascadeResult(
                response_dict=response_dict,
                tier=decision.tier,
                final_model=decision.dispatched_model,
                cascade_attempted=False,
                cascade_escalated=False,
                reasoning=decision.reasoning,
            )

        # Walk tiers from decision.tier up to 3. Track the LAST successful
        # provider call so we can return the highest tier's result on
        # ALL-SOFT-failure exhaustion. For ALL-HARD-failure exhaustion we
        # re-raise the last exception so the chat endpoint's existing
        # ``except Exception`` branch maps it to a 502 with a status='error'
        # log row. Never silently return synthetic empty responses.
        last_response: dict[str, Any] | None = None
        last_tier: int = decision.tier
        last_model: str = decision.dispatched_model
        last_exc: BaseException | None = None
        escalated = False

        for tier in range(decision.tier, 4):
            target = cfg.model_for(decision.policy, tier) or decision.dispatched_model
            try:
                response_dict = await _call(service, target, routing_kwargs)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                if not _is_hard_failure(exc):
                    # Non-allowlisted exception: bubble up unchanged.
                    raise
                log.info(
                    "cascade_hard_trigger",
                    tier=tier,
                    model=target,
                    error=type(exc).__name__,
                )
                # Persist the latest exception so we can re-raise if no
                # tier produces even a soft-fail response.
                last_exc = exc
                last_tier = tier
                last_model = target
                if tier > decision.tier:
                    escalated = True
                continue

            last_response = response_dict
            last_tier = tier
            last_model = target
            if tier > decision.tier:
                escalated = True

            if _is_soft_failure(response_dict):
                log.info(
                    "cascade_soft_trigger",
                    tier=tier,
                    model=target,
                    finish_reason=(response_dict.get("choices") or [{}])[0].get(
                        "finish_reason"
                    ),
                )
                continue

            return CascadeResult(
                response_dict=response_dict,
                tier=tier,
                final_model=target,
                cascade_attempted=(tier != decision.tier),
                cascade_escalated=escalated,
                reasoning=_append_escalation(decision.reasoning, tier, escalated),
            )

        # Exhausted every tier. Two sub-cases:
        # 1. At least ONE tier returned SOMETHING (soft-fail). Return the
        #    latest provider response. cascade_attempted/escalated reflect
        #    whether we moved off the original tier.
        # 2. EVERY tier raised. Re-raise the latest exception so the chat
        #    endpoint maps it to HTTP 502 + status='error' log row.
        if last_response is None:
            assert last_exc is not None  # driven by the continue branches above
            raise last_exc
        return CascadeResult(
            response_dict=last_response,
            tier=last_tier,
            final_model=last_model,
            cascade_attempted=True,
            cascade_escalated=escalated,
            reasoning=_append_escalation(
                decision.reasoning, last_tier, escalated
            ),
        )


async def _call(
    service: Any,
    model: str,
    routing_kwargs: dict[str, Any],
) -> dict[str, Any]:
    """Invoke ``service.acompletion`` and shape the result into a dict."""
    response = await service.acompletion(
        model=model,
        stream=False,
        **routing_kwargs,
    )
    try:
        return response.model_dump(exclude_none=True)
    except Exception:
        import json
        return json.loads(response.json())


def _append_escalation(base: str, tier: int, escalated: bool) -> str:
    suffix = f"final_tier={tier};final_escalated={1 if escalated else 0}"
    if "final_tier=" in base:
        # Replace the prior attempt's final_* fields with the new outcome.
        head, _, _tail = base.rpartition("final_tier=")
        return f"{head}{suffix}"
    return f"{base};{suffix}"


__all__ = ["CascadeRunner", "CascadeResult"]
