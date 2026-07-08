"""Unit tests for the Phase 3 :class:`CascadeRunner`.

Uses an in-memory stub service to avoid invoking LiteLLM. Tests cover:
- Single-shot when cascade is disabled.
- Single-shot when the decision has ``bypass=True``.
- Trigger detection: ``length`` / ``content_filter`` finish_reason, empty content.
- Trigger detection: hard exception (timeout-like).
- Trigger detection: a non-trigger exception propagates.
- Escalation: 1st attempt triggers → 2nd attempt succeeds, fields populated.
- Exhaustion: every tier soft-failed → returns the LAST attempted result.
"""
from __future__ import annotations

import asyncio
from typing import Any

import pytest

from app.core.router_config import get_router_config
from app.services.cascade_runner import (
    CascadeRunner,
    _is_hard_failure,
    _is_soft_failure,
)
from app.services.complexity_router import RoutingDecision


# ---------------------------------------------------------------------------
# Stub service + fakes
# ---------------------------------------------------------------------------


class _StubService:
    """Mimics ``LiteLLMService.acompletion`` with a programmable sequence."""

    def __init__(self, sequence: list[Any]) -> None:
        self._sequence = list(sequence)
        self.calls: list[str] = []

    async def acompletion(self, *, model: str, messages=None, **kwargs):
        self.calls.append(model)
        if not self._sequence:
            raise RuntimeError("no scripted response left")
        next_item = self._sequence.pop(0)
        if isinstance(next_item, BaseException):
            raise next_item
        return _StubResponse(model=model, data=next_item)


class _StubResponse:
    """Mimics enough of a LiteLLM ``ModelResponse`` for our needs."""

    def __init__(self, model: str, data: dict[str, Any]) -> None:
        self._model = model
        self._data = data

    def model_dump(self, exclude_none: bool = True) -> dict[str, Any]:
        out = {"model": self._model}
        out.update(self._data)
        return out


def _good_response(content: str = "ok") -> dict[str, Any]:
    return {
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": content},
                "finish_reason": "stop",
            }
        ],
        "usage": {"prompt_tokens": 5, "completion_tokens": 1, "total_tokens": 6},
    }


def _truncated_response() -> dict[str, Any]:
    return {
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": "partial..."},
                "finish_reason": "length",
            }
        ],
        "usage": {"prompt_tokens": 5, "completion_tokens": 1, "total_tokens": 6},
    }


def _content_filter_response() -> dict[str, Any]:
    return {
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": "blocked"},
                "finish_reason": "content_filter",
            }
        ],
        "usage": {"prompt_tokens": 5, "completion_tokens": 1, "total_tokens": 6},
    }


def _empty_response() -> dict[str, Any]:
    return {
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": "  "},
                "finish_reason": "stop",
            }
        ],
        "usage": {"prompt_tokens": 5, "completion_tokens": 0, "total_tokens": 5},
    }


def _decision_for(
    policy: str = "balanced", tier: int = 2, bypass: bool = False
) -> RoutingDecision:
    cfg = get_router_config()
    dispatched = "" if bypass else (cfg.model_for(policy, tier) or "")
    return RoutingDecision(
        tier=tier,
        policy=policy,
        requested_model="gpt-4o",
        dispatched_model=dispatched,
        reasoning=(
            f"tier={tier};policy={policy};requested=gpt-4o;"
            f"dispatched={dispatched};escalated=0"
        ),
        bypass=bypass,
    )


# ---------------------------------------------------------------------------
# Trigger detection
# ---------------------------------------------------------------------------


def test_soft_failure_detects_truncated() -> None:
    assert _is_soft_failure(_truncated_response()) is True


def test_soft_failure_detects_content_filter() -> None:
    """``content_filter`` finish_reason also warrants a cascade escalation."""
    assert _is_soft_failure(_content_filter_response()) is True


def test_soft_failure_detects_empty_content() -> None:
    assert _is_soft_failure(_empty_response()) is True


def test_soft_failure_passes_normal_response() -> None:
    assert _is_soft_failure(_good_response("fine")) is False


def test_hard_failure_classifies_real_timeout_exception() -> None:
    """Phase 3 MVP allowlist: real ``TimeoutError`` instances (and
    ``asyncio.TimeoutError``, ``ConnectionError``) are hard failures. We
    deliberately do NOT match class-name substrings for arbitrary exception
    classes — see ``test_hard_failure_does_not_match_unrelated_substring``.
    """
    assert _is_hard_failure(TimeoutError("upstream timeout")) is True
    assert _is_hard_failure(ConnectionError("dns")) is True


def test_hard_failure_classifies_known_provider_exception_types() -> None:
    """``Timeout`` itself (any subclass) is a hard trigger via isinstance."""

    class _MockLiteLLMTimeout(TimeoutError): ...

    err: BaseException = _MockLiteLLMTimeout()
    # isinstance(TimeoutError) and isinstance(ConnectionError) are part of
    # the safe allowlist.
    assert _is_hard_failure(err) is True


def test_hard_failure_does_not_classify_value_error() -> None:
    assert _is_hard_failure(ValueError("bad input")) is False


def test_hard_failure_does_not_match_unrelated_substring() -> None:
    """A custom exception whose name contains ``'auth'`` as a substring is
    NOT automatically a hard failure unless its type is allowlisted."""

    class _AuthWarningSubclass(UserWarning): ...

    assert _is_hard_failure(_AuthWarningSubclass("authorization reset")) is False


# ---------------------------------------------------------------------------
# Cascade runner behaviour
# ---------------------------------------------------------------------------


def test_single_shot_when_cascade_disabled() -> None:
    svc = _StubService([_good_response("first")])
    decision = _decision_for()
    result = asyncio.run(
        CascadeRunner().run(
            decision=decision,
            routing_kwargs={"messages": []},
            enable_cascade=False,
            service=svc,
        )
    )
    assert result.cascade_attempted is False
    assert result.cascade_escalated is False
    assert svc.calls == ["gemini-1.5-flash"]
    assert result.final_model == "gemini-1.5-flash"


def test_single_shot_when_decision_bypasses() -> None:
    svc = _StubService([_good_response("first")])
    decision = RoutingDecision(
        tier=0,
        policy="balanced",
        requested_model="gpt-4o",
        dispatched_model="gpt-4o",
        reasoning="bypass",
        bypass=True,
    )
    result = asyncio.run(
        CascadeRunner().run(
            decision=decision,
            routing_kwargs={"messages": []},
            enable_cascade=True,  # would normally cascade; bypass wins
            service=svc,
        )
    )
    assert result.cascade_attempted is False
    assert result.cascade_escalated is False
    assert svc.calls == ["gpt-4o"]


def test_cascade_promotes_on_hard_failure() -> None:
    """1st attempt hard-fails → 2nd attempt on next tier succeeds."""
    cfg = get_router_config()
    tier_one_model = cfg.model_for("balanced", 2)  # tier 2 -> gemini-1.5-flash
    tier_two_model = cfg.model_for("balanced", 3)  # tier 3 -> gpt-4o
    svc = _StubService(
        [TimeoutError("upstream timeout"), _good_response("recovered")]
    )
    decision = _decision_for(policy="balanced", tier=2)
    result = asyncio.run(
        CascadeRunner().run(
            decision=decision,
            routing_kwargs={"messages": []},
            enable_cascade=True,
            service=svc,
        )
    )
    assert result.cascade_attempted is True
    assert result.cascade_escalated is True
    assert result.tier == 3
    assert result.final_model == tier_two_model
    assert svc.calls == [tier_one_model, tier_two_model]


def test_cascade_promotes_on_soft_truncation() -> None:
    """Truncated response on tier 2 → tier 3 succeeds."""
    cfg = get_router_config()
    svc = _StubService([_truncated_response(), _good_response("final")])
    decision = _decision_for(policy="balanced", tier=2)
    result = asyncio.run(
        CascadeRunner().run(
            decision=decision,
            routing_kwargs={"messages": []},
            enable_cascade=True,
            service=svc,
        )
    )
    assert result.cascade_attempted is True
    assert result.tier == 3
    assert result.final_model == cfg.model_for("balanced", 3)


def test_cascade_promotes_on_content_filter() -> None:
    cfg = get_router_config()
    svc = _StubService([_content_filter_response(), _good_response("ok")])
    decision = _decision_for(policy="balanced", tier=2)
    result = asyncio.run(
        CascadeRunner().run(
            decision=decision,
            routing_kwargs={"messages": []},
            enable_cascade=True,
            service=svc,
        )
    )
    assert result.tier == 3
    assert result.final_model == cfg.model_for("balanced", 3)


def test_cascade_first_attempt_success_no_escalation() -> None:
    svc = _StubService([_good_response("great")])
    decision = _decision_for(policy="balanced", tier=2)
    result = asyncio.run(
        CascadeRunner().run(
            decision=decision,
            routing_kwargs={"messages": []},
            enable_cascade=True,
            service=svc,
        )
    )
    assert result.cascade_attempted is False
    assert result.cascade_escalated is False
    assert result.tier == 2
    assert svc.calls == ["gemini-1.5-flash"]


def test_cascade_at_top_tier_returns_top_response_directly() -> None:
    """If the start tier is already 3, a single successful call wins; no loop."""
    svc = _StubService([_good_response("good-enough")])
    decision = _decision_for(policy="balanced", tier=3)
    result = asyncio.run(
        CascadeRunner().run(
            decision=decision,
            routing_kwargs={"messages": []},
            enable_cascade=True,
            service=svc,
        )
    )
    assert result.cascade_attempted is False
    assert result.cascade_escalated is False
    assert result.tier == 3
    assert result.final_model == "gpt-4o"
    assert svc.calls == ["gpt-4o"]


def test_non_trigger_exception_propagates() -> None:
    """ValueError isn't a hard trigger — it bubbles up unchanged."""

    class _StubServiceRaise:
        async def acompletion(self, **_kw):
            raise ValueError("provider refused")

    decision = _decision_for(policy="balanced", tier=2)
    with pytest.raises(ValueError, match="provider refused"):
        asyncio.run(
            CascadeRunner().run(
                decision=decision,
                routing_kwargs={"messages": []},
                enable_cascade=True,
                service=_StubServiceRaise(),
            )
        )


def test_exhaustion_returns_last_soft_fail_response() -> None:
    """If every tier soft-fails, the runner returns the LAST attempted
    response (no extra 4th call) — that's the best-effort we can do.
    """
    cfg = get_router_config()
    tier2 = cfg.model_for("balanced", 2)
    tier3 = cfg.model_for("balanced", 3)
    svc = _StubService(
        [
            _truncated_response(),
            _empty_response(),  # tier 2 empty, tier 3 also empty
        ]
    )
    decision = _decision_for(policy="balanced", tier=2)
    result = asyncio.run(
        CascadeRunner().run(
            decision=decision,
            routing_kwargs={"messages": []},
            enable_cascade=True,
            service=svc,
        )
    )
    assert result.cascade_attempted is True
    assert result.cascade_escalated is True
    assert result.tier == 3
    assert result.final_model == tier3
    # No extra 4th call after exhausting tiers.
    assert svc.calls == [tier2, tier3]


def test_cascade_all_tiers_hard_fail_raises() -> None:
    """If every tier raises an allowlisted hard-failure, the LATEST exception
    bubbles up unchanged so the chat endpoint maps it to HTTP 502 + a
    status='error' log row. No silent 200-OK with empty choices.
    """
    cfg = get_router_config()
    svc = _StubService(
        [
            TimeoutError("tier 2 timeout"),
            TimeoutError("tier 3 timeout"),
        ]
    )
    decision = _decision_for(policy="balanced", tier=2)
    with pytest.raises(TimeoutError, match="tier 3 timeout"):
        asyncio.run(
            CascadeRunner().run(
                decision=decision,
                routing_kwargs={"messages": []},
                enable_cascade=True,
                service=svc,
            )
        )
    assert svc.calls == [
        cfg.model_for("balanced", 2),
        cfg.model_for("balanced", 3),
    ]


def test_cascade_first_tier_hard_fail_second_succeeds_does_not_raise() -> None:
    """Sanity: a single tier-2 hard-fail followed by a tier-3 success must
    NOT raise; the runner returns the successful tier-3 response.
    """
    svc = _StubService(
        [TimeoutError("tier 2 timeout"), _good_response("recovered")]
    )
    decision = _decision_for(policy="balanced", tier=2)
    result = asyncio.run(
        CascadeRunner().run(
            decision=decision,
            routing_kwargs={"messages": []},
            enable_cascade=True,
            service=svc,
        )
    )
    assert result.cascade_attempted is True
    assert result.cascade_escalated is True
    assert result.tier == 3
