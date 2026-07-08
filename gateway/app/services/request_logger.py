"""Inserts and updates ``Request`` rows.

Two call patterns:

- ``RequestLogger(session).log_request(...)`` — for the **non-streaming**
  path, using the request-scoped ``AsyncSession`` from the FastAPI
  dependency.
- ``log_request_stats(stats, ...)`` (module-level coroutine) — for the
  **streaming** path, called from a Starlette ``BackgroundTask`` with its
  own short-lived ``AsyncSession``. This avoids tying up the request
  session while the client reads the SSE stream, and survives client
  disconnects (the background task still runs after the generator is
  cancelled).

Phase 2 adds the cache accounting: when ``cache_hit=True`` the served
response carries ``cost_total_usd = 0`` and ``savings_cache_usd`` is filled
with what the call *would* have cost on ``model_requested`` for the cached
token counts.

Phase 3 adds the router / cascade accounting (``routing_tier``,
``routing_reasoning``, ``cascade_attempted``).

Phase 4 adds the compression accounting (``compression_applied``,
``compression_input_tokens_before/after``, ``savings_compression_usd``).
The dollar figure for compression savings is computed here (not in the
compression service) because this layer owns ``model_used`` after the
router / cascade have settled; the service only reports token counts.
"""
from __future__ import annotations

import uuid
from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.pricing import compute_cost, get_price
from app.db.models import Request
from app.db.session import async_session_factory
from app.utils.stats import RequestStats

# ---------------------------------------------------------------------------
# Pricing / savings calculations
# ---------------------------------------------------------------------------


def _compute_savings(
    model_used: str,
    model_requested: str,
    input_tokens: int | None,
    output_tokens: int | None,
) -> tuple[Decimal, Decimal, Decimal, Decimal, Decimal]:
    """Return ``(cost_in, cost_out, cost_total, cost_baseline, savings_routing)``.

    All five values are non-negative ``Decimal``; returns zeros when pricing
    or token counts are unknown.
    """
    cost_in, cost_out, cost_total = compute_cost(
        model_used, input_tokens, output_tokens
    )
    _, _, baseline_total = compute_cost(
        model_requested, input_tokens, output_tokens
    )
    total_dec = Decimal(str(cost_total))
    baseline_dec = Decimal(str(baseline_total))
    savings_routing = Decimal("0")
    if baseline_dec > total_dec:
        # Only credit "routing savings" when the originally-requested
        # model would have cost more than what we actually called. Phase 1
        # honors the client's model so this is normally zero — Phase 3
        # (router) will make it meaningful.
        savings_routing = baseline_dec - total_dec
    return (
        Decimal(str(cost_in)),
        Decimal(str(cost_out)),
        total_dec,
        baseline_dec,
        savings_routing,
    )


def _compute_compression_savings_usd(
    *,
    tokens_before: int | None,
    tokens_after: int | None,
    served_model: str,
) -> Decimal:
    """Phase 4 compression savings = input-token delta × served-model input rate.

    Returns a non-negative ``Decimal`` rounded to 6 decimal places
    (~0.01 cents). Returns ``Decimal("0")`` when any input is missing,
    no tokens were saved, or pricing is unknown.

    Why compute here (and not in :mod:`app.services.compression_service`):
    the service doesn't know ``model_used`` at compression time (router
    and cascade haven't run yet). The request logger runs at the end of
    the request, after every other layer has settled, so it's the single
    source of truth for the dollar figure.
    """
    if tokens_before is None or tokens_after is None:
        return Decimal("0")
    if tokens_before <= tokens_after:
        return Decimal("0")
    if not served_model:
        return Decimal("0")
    try:
        price = get_price(served_model)
    except Exception:
        return Decimal("0")
    if price is None:
        return Decimal("0")
    delta = tokens_before - tokens_after
    # YAML pricing key is ``input_per_1k`` (USD per 1K tokens).
    raw = float(delta) * float(price["input_per_1k"]) / 1000.0
    return Decimal(str(round(raw, 6)))


# ---------------------------------------------------------------------------
# Non-streaming path
# ---------------------------------------------------------------------------


class RequestLogger:
    """Logger bound to a request-scoped ``AsyncSession``.

    Used by the non-streaming code path.
    """

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def log_request(
        self,
        *,
        api_key_id: uuid.UUID | None,
        client_request_id: str | None,
        endpoint: str,
        model_requested: str,
        model_used: str,
        provider: str,
        status: str,
        input_tokens: int | None,
        output_tokens: int | None,
        latency_ms: int | None,
        request_ip: str | None = None,
        user_agent: str | None = None,
        error_code: str | None = None,
        error_message: str | None = None,
        cache_hit: bool = False,
        cache_type: str | None = None,
        cache_similarity: float | None = None,
        routing_tier: int | None = None,
        routing_reasoning: str | None = None,
        cascade_attempted: bool = False,
        cascade_escalated: bool = False,
        compression_applied: bool = False,
        compression_input_tokens_before: int | None = None,
        compression_input_tokens_after: int | None = None,
    ) -> Request:
        (
            cost_in,
            cost_out,
            total_dec,
            baseline_dec,
            savings_routing,
        ) = _compute_savings(
            model_used=model_used,
            model_requested=model_requested,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
        )

        # On a cache hit we paid nothing to the provider. The "saving" is
        # everything we *would* have paid on the originally-requested
        # model. Phase 3 / Phase 4 inputs are unaffected.
        if cache_hit:
            savings_cache = baseline_dec
            total_dec = Decimal("0")
            cost_in = Decimal("0")
            cost_out = Decimal("0")
        else:
            savings_cache = Decimal("0")

        # Phase 4: compression savings USD (input-delta × served model).
        savings_compression = _compute_compression_savings_usd(
            tokens_before=compression_input_tokens_before,
            tokens_after=compression_input_tokens_after,
            served_model=model_used,
        )

        record = Request(
            id=uuid.uuid4(),
            api_key_id=api_key_id,
            client_request_id=client_request_id,
            endpoint=endpoint,
            model_requested=model_requested,
            model_used=model_used,
            provider=provider,
            status=status,
            error_code=error_code,
            error_message=error_message[:500] if error_message else None,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            total_tokens=(
                (input_tokens or 0) + (output_tokens or 0)
                if input_tokens is not None or output_tokens is not None
                else None
            ),
            cost_input_usd=cost_in,
            cost_output_usd=cost_out,
            cost_total_usd=total_dec,
            cost_baseline_usd=baseline_dec,
            savings_routing_usd=Decimal("0") if cache_hit else savings_routing,
            savings_cache_usd=savings_cache,
            savings_compression_usd=savings_compression,
            latency_ms=latency_ms,
            cache_hit=cache_hit,
            cache_type=cache_type,
            cache_similarity=(
                Decimal(str(round(cache_similarity, 4)))
                if cache_similarity is not None
                else None
            ),
            routing_tier=routing_tier,
            routing_reasoning=routing_reasoning,
            cascade_attempted=cascade_attempted,
            cascade_escalated=cascade_escalated,
            compression_applied=compression_applied,
            compression_input_tokens_before=compression_input_tokens_before,
            compression_input_tokens_after=compression_input_tokens_after,
            request_ip=request_ip,
            user_agent=user_agent,
            created_at=datetime.now(UTC),
        )
        self._session.add(record)
        await self._session.flush()
        return record


# ---------------------------------------------------------------------------
# Streaming path (module-level coroutine: owns its own session)
# ---------------------------------------------------------------------------


async def log_request_stats(
    stats: RequestStats,
    *,
    cache_hit: bool = False,
    cache_type: str | None = None,
    cache_similarity: float | None = None,
    routing_tier: int | None = None,
    routing_reasoning: str | None = None,
    cascade_attempted: bool = False,
    cascade_escalated: bool = False,
    compression_applied: bool = False,
    compression_input_tokens_before: int | None = None,
    compression_input_tokens_after: int | None = None,
) -> None:
    """Background-task-friendly logger: creates its own session and persists.

    Used by the streaming code path via Starlette ``BackgroundTask``. Safe
    to call after a client disconnect because it runs in its own coroutine
    outside the cancelled generator.
    """
    if not stats.model_used:
        # Nothing useful to record (e.g. auth failed before model was chosen)
        return

    (
        cost_in,
        cost_out,
        total_dec,
        baseline_dec,
        savings_routing,
    ) = _compute_savings(
        model_used=stats.model_used,
        model_requested=stats.model_requested,
        input_tokens=stats.input_tokens,
        output_tokens=stats.output_tokens,
    )

    if cache_hit:
        savings_cache = baseline_dec
        total_dec = Decimal("0")
        cost_in = Decimal("0")
        cost_out = Decimal("0")
    else:
        savings_cache = Decimal("0")

    savings_compression = _compute_compression_savings_usd(
        tokens_before=compression_input_tokens_before,
        tokens_after=compression_input_tokens_after,
        served_model=stats.model_used,
    )

    sim_dec = (
        Decimal(str(round(cache_similarity, 4)))
        if cache_similarity is not None
        else None
    )

    async with async_session_factory() as session:
        try:
            result = await session.execute(
                Request.__table__.select().where(Request.id == stats.request_id)
            )
            existing = result.first()
        except Exception:
            existing = None  # table empty / DB unavailable — fall through to insert

        if existing is not None:
            row = await session.get(Request, stats.request_id)
            if row is not None:
                row.status = stats.status
                row.input_tokens = stats.input_tokens
                row.output_tokens = stats.output_tokens
                row.total_tokens = (
                    (stats.input_tokens or 0) + (stats.output_tokens or 0)
                    if stats.input_tokens is not None or stats.output_tokens is not None
                    else None
                )
                row.cost_input_usd = cost_in
                row.cost_output_usd = cost_out
                row.cost_total_usd = total_dec
                row.cost_baseline_usd = baseline_dec
                row.savings_routing_usd = (
                    Decimal("0") if cache_hit else savings_routing
                )
                row.savings_cache_usd = savings_cache
                row.latency_ms = stats.latency_ms
                row.error_code = stats.error_code
                row.error_message = (
                    stats.error_message[:500] if stats.error_message else None
                )
                row.model_used = stats.model_used
                row.provider = stats.provider
                row.cache_hit = cache_hit
                row.cache_type = cache_type
                row.cache_similarity = sim_dec
                row.routing_tier = routing_tier
                row.routing_reasoning = routing_reasoning
                row.cascade_attempted = cascade_attempted or row.cascade_attempted
                row.cascade_escalated = cascade_escalated or row.cascade_escalated
                # Phase 4: only re-write compression fields when this pass
                # actually compressed. Preserves any prior compression values
                # if the request was a no-op (model resolved without
                # compression running again).
                if compression_applied:
                    row.compression_applied = True
                    row.compression_input_tokens_before = (
                        compression_input_tokens_before
                    )
                    row.compression_input_tokens_after = (
                        compression_input_tokens_after
                    )
                    row.savings_compression_usd = savings_compression
        else:
            record = Request(
                id=stats.request_id,
                api_key_id=stats.api_key_id,
                client_request_id=stats.client_request_id,
                endpoint=stats.endpoint,
                model_requested=stats.model_requested,
                model_used=stats.model_used,
                provider=stats.provider,
                status=stats.status,
                error_code=stats.error_code,
                error_message=(
                    stats.error_message[:500] if stats.error_message else None
                ),
                input_tokens=stats.input_tokens,
                output_tokens=stats.output_tokens,
                total_tokens=(
                    (stats.input_tokens or 0) + (stats.output_tokens or 0)
                    if stats.input_tokens is not None or stats.output_tokens is not None
                    else None
                ),
                cost_input_usd=cost_in,
                cost_output_usd=cost_out,
                cost_total_usd=total_dec,
                cost_baseline_usd=baseline_dec,
                savings_routing_usd=Decimal("0") if cache_hit else savings_routing,
                savings_cache_usd=savings_cache,
                savings_compression_usd=savings_compression,
                latency_ms=stats.latency_ms,
                cache_hit=cache_hit,
                cache_type=cache_type,
                cache_similarity=sim_dec,
                routing_tier=routing_tier,
                routing_reasoning=routing_reasoning,
                cascade_attempted=cascade_attempted,
                cascade_escalated=cascade_escalated,
                compression_applied=compression_applied,
                compression_input_tokens_before=compression_input_tokens_before,
                compression_input_tokens_after=compression_input_tokens_after,
                request_ip=stats.request_ip,
                user_agent=stats.user_agent,
                created_at=datetime.now(UTC),
            )
            session.add(record)

        try:
            await session.commit()
        except Exception:
            await session.rollback()
            raise
