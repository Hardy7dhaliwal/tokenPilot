"""Integration tests for the Phase 5 ``/v1/analytics/*`` endpoints.

The test seeds ``Request`` rows directly into the test engine so the
SQL aggregations can be exercised end-to-end. The ``needs_postgres``
skip lives in ``conftest.py``; this file is auto-skipped there.
"""
from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.core.security import generate_api_key
from app.db.models import APIKey, Request

pytestmark = pytest.mark.skipif(
    not pytest.importorskip("pytest_asyncio"),
    reason="pytest-asyncio not installed",
)


def _make_request_row(
    *,
    api_key_id: uuid.UUID,
    cost: Decimal = Decimal("0.001"),
    baseline: Decimal = Decimal("0.002"),
    sav_routing: Decimal = Decimal("0"),
    sav_cache: Decimal = Decimal("0"),
    sav_compression: Decimal = Decimal("0"),
    cache_hit: bool = False,
    compression_applied: bool = False,
    routing_tier: int | None = 1,
    input_tokens: int = 100,
    output_tokens: int = 20,
    model_used: str = "gpt-4o-mini",
    created_at: datetime | None = None,
) -> Request:
    return Request(
        id=uuid.uuid4(),
        api_key_id=api_key_id,
        endpoint="chat.completions",
        model_requested="gpt-4o",
        model_used=model_used,
        provider="openai",
        status="success",
        cost_total_usd=cost,
        cost_baseline_usd=baseline,
        savings_routing_usd=sav_routing,
        savings_cache_usd=sav_cache,
        savings_compression_usd=sav_compression,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        cache_hit=cache_hit,
        compression_applied=compression_applied,
        routing_tier=routing_tier,
        created_at=created_at or datetime.now(UTC),
    )


async def _seed(engine, api_key_id: uuid.UUID, rows: list[Request]) -> None:
    """Insert ``rows`` against the test engine (NOT the prod factory).

    Using the test engine directly avoids the cross-pool concurrency
    that bites the prod ``async_session_factory`` when the conftest
    engine is also active. ``NullPool`` on the test engine means each
    session gets a fresh connection — no sharing, no ``InterfaceError``.
    """
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        for r in rows:
            session.add(r)
        await session.commit()


def _auth(raw: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {raw}"}


@pytest.fixture
async def analytics_api_key(engine):
    """Create a fresh API key row in the test engine and return (api_key, raw_key)."""
    raw, hsh, prefix = generate_api_key()
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        row = APIKey(
            key_hash=hsh,
            key_prefix=prefix,
            name="analytics-test",
            is_active=True,
        )
        session.add(row)
        await session.commit()
        await session.refresh(row)
    return row, raw


async def test_overview_aggregates_savings_and_hit_rate(
    app_with_db, client, analytics_api_key, engine
):
    api_key, raw = analytics_api_key
    rows = [
        _make_request_row(
            api_key_id=api_key.id,
            cost=Decimal("0.01"),
            baseline=Decimal("0.02"),
            sav_routing=Decimal("0.005"),
            sav_cache=Decimal("0.003"),
            sav_compression=Decimal("0.002"),
            cache_hit=True,
            compression_applied=True,
        ),
        _make_request_row(
            api_key_id=api_key.id,
            cost=Decimal("0.02"),
            baseline=Decimal("0.02"),
            sav_routing=Decimal("0"),
            cache_hit=False,
            compression_applied=False,
            routing_tier=2,
        ),
    ]
    await _seed(engine, api_key.id, rows)

    resp = await client.get(
        "/v1/analytics/overview?days=7", headers=_auth(raw)
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["total_requests"] == 2
    assert Decimal(body["total_cost_usd"]) == Decimal("0.03")
    assert Decimal(body["total_savings_usd"]) == Decimal("0.01")
    assert Decimal(body["total_savings_routing_usd"]) == Decimal("0.005")
    assert Decimal(body["total_savings_cache_usd"]) == Decimal("0.003")
    assert Decimal(body["total_savings_compression_usd"]) == Decimal("0.002")
    assert body["cache_hit_rate"] == 0.5
    assert body["compression_applied_count"] == 1


async def test_overview_empty_returns_zeros(
    app_with_db, client, analytics_api_key
):
    _, raw = analytics_api_key
    resp = await client.get(
        "/v1/analytics/overview?days=7", headers=_auth(raw)
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["total_requests"] == 0
    assert Decimal(body["total_cost_usd"]) == 0
    assert body["cache_hit_rate"] == 0.0


async def test_overview_requires_auth(app_with_db, client):
    resp = await client.get("/v1/analytics/overview?days=7")
    assert resp.status_code == 401


async def test_overview_rejects_invalid_days(
    app_with_db, client, analytics_api_key
):
    _, raw = analytics_api_key
    resp = await client.get(
        "/v1/analytics/overview?days=0", headers=_auth(raw)
    )
    assert resp.status_code == 422
    resp = await client.get(
        "/v1/analytics/overview?days=1000", headers=_auth(raw)
    )
    assert resp.status_code == 422


async def test_timeseries_buckets_by_day(
    app_with_db, client, analytics_api_key, engine
):
    api_key, raw = analytics_api_key
    now = datetime.now(UTC)
    rows = [
        _make_request_row(
            api_key_id=api_key.id,
            cost=Decimal("0.01"),
            sav_routing=Decimal("0.005"),
            cache_hit=True,
            created_at=now - timedelta(days=1),
        ),
        _make_request_row(
            api_key_id=api_key.id,
            cost=Decimal("0.02"),
            cache_hit=False,
            created_at=now - timedelta(days=1),
        ),
        _make_request_row(
            api_key_id=api_key.id,
            cost=Decimal("0.03"),
            cache_hit=True,
            created_at=now - timedelta(days=5),
        ),
    ]
    await _seed(engine, api_key.id, rows)

    resp = await client.get(
        "/v1/analytics/timeseries?days=7", headers=_auth(raw)
    )
    assert resp.status_code == 200
    body = resp.json()
    assert len(body) == 2  # two distinct days
    # Sort: most recent day first
    body.sort(key=lambda d: d["date"], reverse=True)
    assert body[0]["requests"] == 2
    assert body[0]["cache_hits"] == 1
    assert body[0]["cache_misses"] == 1
    assert body[1]["requests"] == 1


async def test_top_models_orders_by_cost(
    app_with_db, client, analytics_api_key, engine
):
    api_key, raw = analytics_api_key
    rows = [
        _make_request_row(api_key_id=api_key.id, model_used="gpt-4o", cost=Decimal("0.10")),
        _make_request_row(api_key_id=api_key.id, model_used="gpt-4o", cost=Decimal("0.05")),
        _make_request_row(
            api_key_id=api_key.id, model_used="claude-haiku", cost=Decimal("0.01")
        ),
    ]
    await _seed(engine, api_key.id, rows)

    resp = await client.get(
        "/v1/analytics/top/models?days=7&limit=10", headers=_auth(raw)
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body[0]["model"] == "gpt-4o"
    assert body[0]["requests"] == 2
    assert Decimal(body[0]["cost_total_usd"]) == Decimal("0.15")
    assert body[1]["model"] == "claude-haiku"


async def test_top_keys_returns_caller_only(
    app_with_db, client, analytics_api_key, engine
):
    api_key, raw = analytics_api_key
    await _seed(
        engine,
        api_key.id,
        [_make_request_row(api_key_id=api_key.id, cost=Decimal("0.05"))],
    )
    resp = await client.get(
        "/v1/analytics/top/keys?days=7", headers=_auth(raw)
    )
    assert resp.status_code == 200
    body = resp.json()
    assert len(body) == 1
    assert body[0]["key_prefix"] == api_key.key_prefix
    assert body[0]["name"] == "analytics-test"


async def test_router_tiers_groups_by_tier(
    app_with_db, client, analytics_api_key, engine
):
    api_key, raw = analytics_api_key
    rows = [
        _make_request_row(api_key_id=api_key.id, routing_tier=1),
        _make_request_row(api_key_id=api_key.id, routing_tier=1),
        _make_request_row(api_key_id=api_key.id, routing_tier=2),
        _make_request_row(api_key_id=api_key.id, routing_tier=0),  # bypass
    ]
    await _seed(engine, api_key.id, rows)
    resp = await client.get(
        "/v1/analytics/router/tiers?days=7", headers=_auth(raw)
    )
    assert resp.status_code == 200
    body = resp.json()
    by_tier = {row["tier"]: row["requests"] for row in body}
    assert by_tier == {0: 1, 1: 2, 2: 1}


async def test_analytics_filters_by_api_key(
    app_with_db, client, engine
):
    """A second API key must not see the first's data."""
    raw1, h1, p1 = generate_api_key()
    raw2, h2, p2 = generate_api_key()
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        a1 = APIKey(key_hash=h1, key_prefix=p1, name="k1", is_active=True)
        a2 = APIKey(key_hash=h2, key_prefix=p2, name="k2", is_active=True)
        session.add_all([a1, a2])
        await session.commit()
        await session.refresh(a1)
        await session.refresh(a2)
    await _seed(
        engine,
        a1.id,
        [_make_request_row(api_key_id=a1.id, cost=Decimal("0.10"))],
    )
    await _seed(
        engine,
        a2.id,
        [_make_request_row(api_key_id=a2.id, cost=Decimal("0.50"))],
    )

    r1 = await client.get(
        "/v1/analytics/overview?days=7", headers=_auth(raw1)
    )
    r2 = await client.get(
        "/v1/analytics/overview?days=7", headers=_auth(raw2)
    )
    assert Decimal(r1.json()["total_cost_usd"]) == Decimal("0.10")
    assert Decimal(r2.json()["total_cost_usd"]) == Decimal("0.50")
