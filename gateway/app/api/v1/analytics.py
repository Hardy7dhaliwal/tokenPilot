"""``/v1/analytics/*`` — read-only aggregations for the Phase 5 dashboard.

All endpoints are tenant-scoped: they aggregate only over rows whose
``api_key_id`` matches the caller's API key. This is the right security
model for a single-tenant dashboard ("you see your data"). A future
admin/analytics endpoint can be added for cross-tenant views; for the
MVP we keep it simple.

The SQL aggregations are deliberately Postgres-specific (we use
``func.date_trunc('day', ...)``) because the project ships with a
Postgres container in the docker-compose stack. Aggregations run in the
DB rather than in Python — the ``requests`` table can grow large, so
we don't want to materialise rows over the wire.
"""
from __future__ import annotations

from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Query
from sqlalchemy import Integer, func, select

from app.api.deps import APIKeyDep, SessionDep
from app.db.models import Request
from app.schemas.analytics import (
    OverviewResponse,
    RouterTierBucket,
    TimeseriesDay,
    TopKey,
    TopModel,
)

# Coalesce fallback. Must be a ``Decimal`` literal (not ``int``) so the
# SQLAlchemy ``coalesce`` return type matches the Pydantic ``Decimal``
# fields downstream — mixing ``int`` and ``Numeric`` widens to
# ``Decimal | int`` and trips mypy.
_ZERO = Decimal("0")

router = APIRouter()


# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------


def _days_cutoff(days: int):
    """Postgres-side cutoff: ``NOW() - make_interval(..., days, ...)``.

    Returns a ``timestamptz`` (not an ``interval``) so it compares cleanly
    against ``Request.created_at``, which is also ``timestamptz``.
    Computing the cutoff in SQL keeps Python's clock and Postgres's clock
    from drifting across the network. ``days`` is bound as an int parameter
    after the Pydantic ``Query`` validator clamps it to ``[1, 365]``.
    """
    return func.now() - func.make_interval(0, 0, 0, days, 0, 0, 0)


# ---------------------------------------------------------------------------
# Overview
# ---------------------------------------------------------------------------


@router.get(
    "/overview",
    response_model=OverviewResponse,
    summary="One-shot aggregate totals for the dashboard's KPI cards.",
)
async def overview(
    session: SessionDep,
    api_key: APIKeyDep,
    days: Annotated[int, Query(ge=1, le=365)] = 7,
) -> OverviewResponse:
    cutoff = _days_cutoff(days)
    stmt = select(
        func.count(Request.id).label("total_requests"),
        func.coalesce(func.sum(Request.cost_total_usd), _ZERO).label("total_cost"),
        func.coalesce(func.sum(Request.cost_baseline_usd), _ZERO).label("total_baseline"),
        func.coalesce(func.sum(Request.savings_routing_usd), _ZERO).label("sav_routing"),
        func.coalesce(func.sum(Request.savings_cache_usd), _ZERO).label("sav_cache"),
        func.coalesce(func.sum(Request.savings_compression_usd), _ZERO).label("sav_compression"),
        func.coalesce(func.sum(Request.input_tokens), 0).label("in_tok"),
        func.coalesce(func.sum(Request.output_tokens), 0).label("out_tok"),
        func.coalesce(
            func.sum(func.cast(Request.cache_hit, Integer)), 0
        ).label("cache_hits"),
        func.coalesce(
            func.sum(func.cast(Request.compression_applied, Integer)), 0
        ).label("compression_applied"),
    ).where(
        Request.api_key_id == api_key.id,
        Request.created_at >= cutoff,
    )
    row = (await session.execute(stmt)).one()

    total_requests = int(row.total_requests or 0)
    cache_hits = int(row.cache_hits or 0)
    cache_hit_rate = (cache_hits / total_requests) if total_requests else 0.0
    total_sav = (
        (row.sav_routing or _ZERO)
        + (row.sav_cache or _ZERO)
        + (row.sav_compression or _ZERO)
    )

    return OverviewResponse(
        days=days,
        total_requests=total_requests,
        total_cost_usd=row.total_cost or _ZERO,
        total_baseline_usd=row.total_baseline or _ZERO,
        total_savings_usd=total_sav,
        total_savings_routing_usd=row.sav_routing or _ZERO,
        total_savings_cache_usd=row.sav_cache or _ZERO,
        total_savings_compression_usd=row.sav_compression or _ZERO,
        total_input_tokens=int(row.in_tok or 0),
        total_output_tokens=int(row.out_tok or 0),
        cache_hit_rate=cache_hit_rate,
        compression_applied_count=int(row.compression_applied or 0),
    )


# ---------------------------------------------------------------------------
# Timeseries (per-day)
# ---------------------------------------------------------------------------


@router.get(
    "/timeseries",
    response_model=list[TimeseriesDay],
    summary="Per-UTC-day cost / savings / cache-hit counts.",
)
async def timeseries(
    session: SessionDep,
    api_key: APIKeyDep,
    days: Annotated[int, Query(ge=1, le=365)] = 30,
) -> list[TimeseriesDay]:
    cutoff = _days_cutoff(days)
    # ``date_trunc('day', created_at)`` returns a ``timestamp``. We label
    # it ``date_bucket`` and group / order on it.
    bucket = func.date_trunc("day", Request.created_at).label("date_bucket")
    stmt = (
        select(
            bucket,
            func.count(Request.id).label("requests"),
            func.coalesce(func.sum(Request.cost_total_usd), 0).label("cost_total"),
            func.coalesce(func.sum(Request.cost_baseline_usd), 0).label("cost_baseline"),
            func.coalesce(
                func.sum(
                    Request.savings_routing_usd
                    + Request.savings_cache_usd
                    + Request.savings_compression_usd
                ),
                0,
            ).label("sav_total"),
            func.coalesce(
                func.sum(func.cast(Request.cache_hit, Integer)), 0
            ).label("cache_hits"),
        )
        .where(
            Request.api_key_id == api_key.id,
            Request.created_at >= cutoff,
        )
        .group_by(bucket)
        .order_by(bucket)
    )
    rows = (await session.execute(stmt)).all()
    out: list[TimeseriesDay] = []
    for r in rows:
        requests = int(r.requests or 0)
        cache_hits = int(r.cache_hits or 0)
        out.append(
            TimeseriesDay(
                date=r.date_bucket,
                requests=requests,
                cost_total_usd=r.cost_total or _ZERO,
                cost_baseline_usd=r.cost_baseline or _ZERO,
                savings_total_usd=r.sav_total or _ZERO,
                cache_hits=cache_hits,
                cache_misses=max(requests - cache_hits, 0),
            )
        )
    return out


# ---------------------------------------------------------------------------
# Top models
# ---------------------------------------------------------------------------


@router.get(
    "/top/models",
    response_model=list[TopModel],
    summary="Top-N models by total cost in the window.",
)
async def top_models(
    session: SessionDep,
    api_key: APIKeyDep,
    days: Annotated[int, Query(ge=1, le=365)] = 7,
    limit: Annotated[int, Query(ge=1, le=100)] = 10,
) -> list[TopModel]:
    cutoff = _days_cutoff(days)
    stmt = (
        select(
            Request.model_used.label("model"),
            func.count(Request.id).label("requests"),
            func.coalesce(func.sum(Request.cost_total_usd), 0).label("cost_total"),
            func.coalesce(func.sum(Request.cost_baseline_usd), 0).label("cost_baseline"),
            func.coalesce(func.sum(Request.input_tokens), 0).label("in_tok"),
            func.coalesce(func.sum(Request.output_tokens), 0).label("out_tok"),
        )
        .where(
            Request.api_key_id == api_key.id,
            Request.created_at >= cutoff,
        )
        .group_by(Request.model_used)
        .order_by(func.sum(Request.cost_total_usd).desc())
        .limit(limit)
    )
    rows = (await session.execute(stmt)).all()
    return [
        TopModel(
            model=r.model,
            requests=int(r.requests or 0),
            cost_total_usd=r.cost_total or _ZERO,
            cost_baseline_usd=r.cost_baseline or _ZERO,
            input_tokens=int(r.in_tok or 0),
            output_tokens=int(r.out_tok or 0),
        )
        for r in rows
    ]


# ---------------------------------------------------------------------------
# Top keys (caller's own row only, for the MVP)
# ---------------------------------------------------------------------------


@router.get(
    "/top/keys",
    response_model=list[TopKey],
    summary="Caller-row only for the MVP (admin cross-tenant view is a follow-up).",
)
async def top_keys(
    session: SessionDep,
    api_key: APIKeyDep,
    days: Annotated[int, Query(ge=1, le=365)] = 7,
) -> list[TopKey]:
    cutoff = _days_cutoff(days)
    stmt = select(
        func.count(Request.id).label("requests"),
        func.coalesce(func.sum(Request.cost_total_usd), 0).label("cost_total"),
    ).where(
        Request.api_key_id == api_key.id,
        Request.created_at >= cutoff,
    )
    row = (await session.execute(stmt)).one()
    return [
        TopKey(
            key_prefix=api_key.key_prefix,
            name=api_key.name,
            requests=int(row.requests or 0),
            cost_total_usd=row.cost_total or _ZERO,
        )
    ]


# ---------------------------------------------------------------------------
# Router tier distribution
# ---------------------------------------------------------------------------


@router.get(
    "/router/tiers",
    response_model=list[RouterTierBucket],
    summary="Distribution of routing_tier values (0=bypass, 1/2/3=cascaded).",
)
async def router_tiers(
    session: SessionDep,
    api_key: APIKeyDep,
    days: Annotated[int, Query(ge=1, le=365)] = 7,
) -> list[RouterTierBucket]:
    cutoff = _days_cutoff(days)
    stmt = (
        select(
            Request.routing_tier.label("tier"),
            func.count(Request.id).label("requests"),
            func.coalesce(func.sum(Request.cost_total_usd), 0).label("cost_total"),
        )
        .where(
            Request.api_key_id == api_key.id,
            Request.created_at >= cutoff,
        )
        .group_by(Request.routing_tier)
        .order_by(Request.routing_tier)
    )
    rows = (await session.execute(stmt)).all()
    return [
        RouterTierBucket(
            tier=int(r.tier) if r.tier is not None else 0,
            requests=int(r.requests or 0),
            cost_total_usd=r.cost_total or _ZERO,
        )
        for r in rows
    ]
