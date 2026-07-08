"""Integration tests for the RequestLogger and log_request_stats background path."""
from __future__ import annotations

from decimal import Decimal

import pytest
from sqlalchemy import select

from app.db.models import APIKey, Request
from app.services.request_logger import RequestLogger, log_request_stats
from app.utils.stats import RequestStats
from tests.conftest import needs_postgres

pytestmark = [needs_postgres, pytest.mark.asyncio]


async def test_log_request_persists_costs(db_session):
    raw, hsh, prefix = "x", "h", "p"
    api_key = APIKey(key_hash=hsh, key_prefix=prefix, name="k", is_active=True)
    db_session.add(api_key)
    await db_session.commit()

    logger = RequestLogger(db_session)
    await logger.log_request(
        api_key_id=api_key.id,
        client_request_id=None,
        endpoint="chat.completions",
        model_requested="gpt-4o-mini",
        model_used="gpt-4o-mini",
        provider="openai",
        status="success",
        input_tokens=1000,
        output_tokens=500,
        latency_ms=120,
    )
    row = (await db_session.execute(select(Request))).scalars().one()
    # Pricing: 1000 * 0.00015 + 500 * 0.0006 = 0.00045
    assert abs(row.cost_total_usd - Decimal("0.00045")) < Decimal("1e-6")
    assert row.cost_baseline_usd is not None
    assert row.total_tokens == 1500


async def test_log_request_uses_baseline_for_savings(db_session):
    raw, hsh, prefix = "x", "h", "p"
    api_key = APIKey(key_hash=hsh, key_prefix=prefix, name="k", is_active=True)
    db_session.add(api_key)
    await db_session.commit()

    logger = RequestLogger(db_session)
    # Client asked for gpt-4o but we routed to gpt-4o-mini → savings_routing should be > 0.
    await logger.log_request(
        api_key_id=api_key.id,
        client_request_id=None,
        endpoint="chat.completions",
        model_requested="gpt-4o",
        model_used="gpt-4o-mini",
        provider="openai",
        status="success",
        input_tokens=1000,
        output_tokens=500,
        latency_ms=200,
    )
    row = (await db_session.execute(select(Request))).scalars().one()
    assert row.cost_total_usd < row.cost_baseline_usd
    assert row.savings_routing_usd > Decimal("0")
    expected_baseline = (1000 / 1000.0) * 0.0025 + (500 / 1000.0) * 0.01
    expected_total = (1000 / 1000.0) * 0.00015 + (500 / 1000.0) * 0.0006
    assert abs(row.cost_baseline_usd - Decimal(str(expected_baseline))) < Decimal("1e-6")
    assert abs(row.cost_total_usd - Decimal(str(expected_total))) < Decimal("1e-5")


async def test_log_request_records_error_status(db_session):
    raw, hsh, prefix = "x", "h", "p"
    api_key = APIKey(key_hash=hsh, key_prefix=prefix, name="k", is_active=True)
    db_session.add(api_key)
    await db_session.commit()

    logger = RequestLogger(db_session)
    await logger.log_request(
        api_key_id=api_key.id,
        client_request_id=None,
        endpoint="chat.completions",
        model_requested="gpt-4o-mini",
        model_used="gpt-4o-mini",
        provider="openai",
        status="error",
        input_tokens=None,
        output_tokens=None,
        latency_ms=10,
        error_code="APIError",
        error_message="upstream timeout " + "x" * 600,  # truncated to 500
    )
    row = (await db_session.execute(select(Request))).scalars().one()
    assert row.status == "error"
    assert row.error_code == "APIError"
    assert row.error_message is not None
    assert len(row.error_message) <= 500


async def test_log_request_stats_creates_row(engine):
    """The streaming-path background logger should persist via its own session."""

    factory = async_sessionmaker(engine, expire_on_commit=False)

    # Seed an api_key in the test engine so the FK is valid.
    async with factory() as session:
        api_key = APIKey(key_hash="streamhash", key_prefix="streamx", name="stream", is_active=True)
        session.add(api_key)
        await session.commit()
        api_key_id = api_key.id

    stats = RequestStats(
        api_key_id=api_key_id,
        endpoint="chat.completions",
        model_requested="gpt-4o-mini",
        model_used="gpt-4o-mini",
        provider="openai",
        status="success",
        input_tokens=10,
        output_tokens=20,
        latency_ms=200,
    )
    await log_request_stats(stats)

    # Read back from the engine.
    from sqlalchemy.ext.asyncio import async_sessionmaker as _af
    async with _af(engine, expire_on_commit=False)() as session:
        rows = (await session.execute(select(Request))).scalars().all()
        assert any(r.id == stats.request_id for r in rows)
        row = next(r for r in rows if r.id == stats.request_id)
        assert row.status == "success"
        assert row.latency_ms == 200
