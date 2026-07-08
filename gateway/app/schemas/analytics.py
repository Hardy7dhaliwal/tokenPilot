"""Internal DTOs used by the admin / dashboard endpoints (Phase 5)."""
from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel, Field

# ---------------------------------------------------------------------------
# Per-request DTOs (already used by future per-request endpoints)
# ---------------------------------------------------------------------------


class SavingsBreakdown(BaseModel):
    savings_routing_usd: Decimal = Decimal("0")
    savings_cache_usd: Decimal = Decimal("0")
    savings_compression_usd: Decimal = Decimal("0")
    savings_total_usd: Decimal = Decimal("0")


class RequestSummary(BaseModel):
    id: str
    endpoint: str
    model_requested: str
    model_used: str
    status: str
    total_tokens: int | None
    cost_total_usd: Decimal | None
    cost_baseline_usd: Decimal | None
    savings: SavingsBreakdown
    latency_ms: int | None
    created_at: datetime


# ---------------------------------------------------------------------------
# Phase 5 — aggregated analytics DTOs
# ---------------------------------------------------------------------------


class OverviewResponse(BaseModel):
    """One-shot aggregate for the dashboard's KPI cards.

    All cost values are USD. ``cache_hit_rate`` is a fraction in ``[0.0, 1.0]``.
    The per-source savings columns (routing / cache / compression) match the
    ``Request.savings_*_usd`` columns; their sum is ``savings_total_usd``.
    """

    days: int = Field(ge=1, le=365)
    total_requests: int = 0
    total_cost_usd: Decimal = Decimal("0")
    total_baseline_usd: Decimal = Decimal("0")
    total_savings_usd: Decimal = Decimal("0")
    total_savings_routing_usd: Decimal = Decimal("0")
    total_savings_cache_usd: Decimal = Decimal("0")
    total_savings_compression_usd: Decimal = Decimal("0")
    total_input_tokens: int = 0
    total_output_tokens: int = 0
    cache_hit_rate: float = 0.0
    compression_applied_count: int = 0


class TimeseriesDay(BaseModel):
    """One row per UTC day in the requested window.

    ``date`` is the start-of-day UTC timestamp (midnight). Empty days
    (no requests) are NOT returned by the server — the dashboard is
    responsible for filling gaps if it needs a continuous axis.
    """

    date: datetime
    requests: int = 0
    cost_total_usd: Decimal = Decimal("0")
    cost_baseline_usd: Decimal = Decimal("0")
    savings_total_usd: Decimal = Decimal("0")
    cache_hits: int = 0
    cache_misses: int = 0


class TopModel(BaseModel):
    """One row of the top-N-models leaderboard."""

    model: str
    requests: int
    cost_total_usd: Decimal
    cost_baseline_usd: Decimal
    input_tokens: int = 0
    output_tokens: int = 0


class TopKey(BaseModel):
    """One row of the top-N-API-keys leaderboard (only when caller is admin
    AND opts in; non-admin callers get an empty list). For the MVP we
    always return the caller's own row so the dashboard's "you" card works.
    """

    key_prefix: str
    name: str
    requests: int
    cost_total_usd: Decimal


class RouterTierBucket(BaseModel):
    """One row of the router-tier distribution."""

    tier: int  # 0 = bypass, 1/2/3 = cascaded tier
    requests: int
    cost_total_usd: Decimal
