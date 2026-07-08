"""Unit tests for the Phase 3 :class:`ComplexityRouter`.

No Postgres needed. Token counting is patched via a monkeypatched
``litellm.token_counter`` so the test is deterministic.
"""
from __future__ import annotations

import asyncio
from unittest.mock import patch

import pytest

from app.core.router_config import RouterConfig, get_router_config
from app.schemas.chat import ChatCompletionRequest, ChatMessage
from app.services.complexity_router import (
    _VALID_POLICIES,
    _classify_tier,
    _normalise_policy,
    decide_route,
)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def body_short() -> ChatCompletionRequest:
    return ChatCompletionRequest(
        model="gpt-4o-mini",
        messages=[ChatMessage(role="user", content="hi")],
    )


@pytest.fixture
def body_long() -> ChatCompletionRequest:
    long_text = "lorem ipsum " * 500  # ~3k tokens by gpt-3.5-turbo estimate
    return ChatCompletionRequest(
        model="gpt-4o",
        messages=[ChatMessage(role="user", content=long_text)],
    )


@pytest.fixture
def body_unknown_model() -> ChatCompletionRequest:
    return ChatCompletionRequest(
        model="some-unknown/custom-model",
        messages=[ChatMessage(role="user", content="hi")],
    )


def _stub_token_count(n: int):
    """Return a fake ``litellm.token_counter`` that returns ``n`` always."""

    def _tc(model: str, messages=None, **kwargs):
        return n

    return _tc


# ---------------------------------------------------------------------------
# Policy normalisation
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("policy", list(_VALID_POLICIES))
def test_normalise_policy_accepts_supported(policy: str) -> None:
    assert _normalise_policy(policy) == policy


def test_normalise_policy_defaults_unknown_to_balanced() -> None:
    assert _normalise_policy("unknown") == "balanced"
    assert _normalise_policy(None) == "balanced"
    assert _normalise_policy("") == "balanced"


# ---------------------------------------------------------------------------
# Tier classification
# ---------------------------------------------------------------------------


def test_classify_tier_short() -> None:
    assert _classify_tier(50) == 1
    assert _classify_tier(256) == 1


def test_classify_tier_mid() -> None:
    assert _classify_tier(257) == 2
    assert _classify_tier(2048) == 2


def test_classify_tier_long() -> None:
    assert _classify_tier(2049) == 3
    assert _classify_tier(100_000) == 3


def test_classify_tier_default_on_none_is_one() -> None:
    """None token counts (counter failure) must NOT silently inflate the tier."""
    assert _classify_tier(None) == 1


# ---------------------------------------------------------------------------
# decide_route (all call asyncio.run to drive async helpers from sync tests)
# ---------------------------------------------------------------------------


def test_decide_route_short_balanced_dispatches_to_mini(body_short) -> None:
    """Tier=1 + balanced → ``gpt-4o-mini``."""
    with patch(
        "app.services.complexity_router.litellm.token_counter",
        _stub_token_count(50),
    ):
        decision = asyncio.run(
            decide_route(body_short, routing_policy="balanced")
        )
    assert not decision.bypass
    assert decision.tier == 1
    assert decision.policy == "balanced"
    assert decision.dispatched_model == "gpt-4o-mini"
    assert "escalated=0" in decision.reasoning


def test_decide_route_long_max_savings_picks_cheapest(body_long) -> None:
    """Tier=3 + max_savings → ``claude-3-5-haiku-latest``."""
    with patch(
        "app.services.complexity_router.litellm.token_counter",
        _stub_token_count(5000),
    ):
        decision = asyncio.run(
            decide_route(body_long, routing_policy="max_savings")
        )
    assert decision.tier == 3
    assert decision.policy == "max_savings"
    assert decision.dispatched_model == "claude-3-5-haiku-latest"


def test_decide_route_max_quality_locked_to_premium(
    body_short, body_long
) -> None:
    """Regardless of tier, max_quality maps lower tiers to ``gpt-4o`` and tier-3 to ``claude-3-5-sonnet-latest``."""
    with patch(
        "app.services.complexity_router.litellm.token_counter",
        _stub_token_count(50),
    ):
        short_decision = asyncio.run(
            decide_route(body_short, routing_policy="max_quality")
        )
    with patch(
        "app.services.complexity_router.litellm.token_counter",
        _stub_token_count(10000),
    ):
        long_decision = asyncio.run(
            decide_route(body_long, routing_policy="max_quality")
        )
    assert short_decision.dispatched_model == "gpt-4o"
    assert long_decision.dispatched_model == "claude-3-5-sonnet-latest"


def test_decide_route_unknown_model_bypasses(body_unknown_model) -> None:
    """Pricing-table miss ⇒ pass through unmodified, no risk to baseline math."""
    with patch(
        "app.services.complexity_router.litellm.token_counter",
        _stub_token_count(50),
    ):
        decision = asyncio.run(
            decide_route(body_unknown_model, routing_policy="balanced")
        )
    assert decision.bypass is True
    assert decision.tier == 0
    assert decision.dispatched_model == "some-unknown/custom-model"
    assert "reason=requested_model_not_priced" in decision.reasoning


def test_decide_route_stream_bypasses(body_short) -> None:
    body_short.stream = True
    with patch(
        "app.services.complexity_router.litellm.token_counter",
        _stub_token_count(50),
    ):
        decision = asyncio.run(
            decide_route(body_short, routing_policy="balanced")
        )
    assert decision.bypass is True
    assert "reason=router_disabled_or_stream" in decision.reasoning


def test_decide_route_router_disabled_bypasses(
    body_short, monkeypatch
) -> None:
    """When the YAML ``router.enabled`` is False, the router gives up."""
    monkeypatch.setattr(RouterConfig, "enabled", property(lambda self: False))
    get_router_config.cache_clear()
    with patch(
        "app.services.complexity_router.litellm.token_counter",
        _stub_token_count(50),
    ):
        decision = asyncio.run(
            decide_route(body_short, routing_policy="balanced")
        )
    assert decision.bypass is True
    assert decision.dispatched_model == body_short.model


def test_decide_route_token_counter_failure_falls_to_tier_1(body_short) -> None:
    """A None token count causes tier=1 (cheap, never over-escalate)."""

    def _raise(*_a, **_kw):
        raise RuntimeError("boom")

    with patch(
        "app.services.complexity_router.litellm.token_counter", _raise
    ):
        decision = asyncio.run(
            decide_route(body_short, routing_policy="balanced")
        )
    assert not decision.bypass
    assert decision.tier == 1
    assert decision.dispatched_model == "gpt-4o-mini"
    assert "tokens=?" in decision.reasoning
