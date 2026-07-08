"""Phase 4 end-to-end smoke test.

Exercises the full HTTP path against the live ``app_with_db`` + ``client``
fixtures defined in :mod:`tests.conftest`. The flow under test:

  cache check (miss) → compression → router → cascade (off) → LiteLLM
  (mocked) → request_logger → requests table

The test is auto-skipped when Postgres is not reachable
(see ``conftest.postgres_available``); to run it locally:

  docker compose up -d postgres
  cd gateway && pytest tests/test_phase4_smoke.py -v

What it asserts:

  (a) ``X-Tokenpilot-Compression-Applied: 1`` on the response.
  (b) ``X-Tokenpilot-Compression-Tokens-Before`` > ``-Tokens-After`` —
      compression actually reduced the prompt.
  (c) ``X-Tokenpilot-Compression-Savings-USD`` is parseable and > 0.
  (d) The ``requests`` table has a row with ``compression_applied=True``
      and ``savings_compression_usd > 0``.

LiteLLM is patched at the class level so the test needs no real API
key. The fake response carries deterministic ``usage`` so the cost
columns line up with the assertions.
"""
from __future__ import annotations

from decimal import Decimal
from typing import Any
from unittest.mock import patch

import pytest
from sqlalchemy import select

from app.core.security import generate_api_key
from app.db.models import APIKey, Request
from app.services.litellm_service import LiteLLMService

# Re-use the conftest's reachability check.
from tests.conftest import postgres_available  # noqa: F401  (test infra)

needs_postgres = pytest.mark.skipif(
    not postgres_available(),
    reason="Postgres not reachable. Start via `docker compose up -d postgres`.",
)


# 12k-token prompt — heavy pleonasms so compression has obvious work.
# 200 × ~60 chars ≈ 12 000 chars. Each 4 chars ≈ 1 token → ~3 000 tokens,
# but we want to actually test the budget trim too, so we'll override
# ``max_history_tokens`` in this test to a smaller number via a local
# YAML patch if the test is being run with a fresh schema.
PROMPT_TEXT = (
    "In order to do this carefully, we need to, in order to proceed, "
    "ensure that, due to the fact that the data is in light of the fact "
    "that the model is processing, the response will be correct. "
) * 200


class _AttrDict:
    """LiteLLM ModelResponse stand-in (matches conftest._AttrDict).

    The ``model_dump`` is recursive so that ``choices[*]`` and ``usage``
    sub-objects also become plain dicts — required for the FastAPI
    ``JSONResponse`` to serialise the response without blowing up on
    ``TypeError: Object of type _AttrDict is not JSON serializable``.
    """

    def __init__(self, **kw: Any) -> None:
        for k, v in kw.items():
            setattr(self, k, v)

    def get(self, k: str, default: Any = None) -> Any:
        return getattr(self, k, default)

    def model_dump(self, exclude_none: bool = False) -> dict[str, Any]:
        d = _to_plain(self)
        if exclude_none:
            d = {k: v for k, v in d.items() if v is not None}
        return d


def _to_plain(obj: Any) -> Any:
    """Recursively convert ``_AttrDict`` (and lists of them) into plain
    ``dict`` / ``list`` so the result round-trips through ``json.dumps``.
    """
    if isinstance(obj, _AttrDict):
        return {
            k: _to_plain(v)
            for k, v in vars(obj).items()
            if not k.startswith("_")
        }
    if isinstance(obj, list):
        return [_to_plain(x) for x in obj]
    if isinstance(obj, dict):
        return {k: _to_plain(v) for k, v in obj.items()}
    return obj


def _fake_response() -> _AttrDict:
    return _AttrDict(
        id="chatcmpl-phase4-smoke",
        object="chat.completion",
        created=1234567890,
        model="gpt-4o-mini",
        choices=[
            _AttrDict(
                index=0,
                message=_AttrDict(role="assistant", content="ok"),
                finish_reason="stop",
            )
        ],
        usage=_AttrDict(
            prompt_tokens=200, completion_tokens=2, total_tokens=202
        ),
    )


async def _fake_acompletion(self, *, model: str, messages=None, stream: bool = False, **kwargs: Any) -> _AttrDict:
    return _fake_response()


@needs_postgres
async def test_phase4_compression_smoke_end_to_end(client, db_session, app_with_db) -> None:
    # --- 1. seed an API key with enable_compression=True ---------------
    raw_key, key_hash, key_prefix = generate_api_key()
    api_key = APIKey(
        key_hash=key_hash,
        key_prefix=key_prefix,
        name="phase4-smoke",
        enable_compression=True,
        is_active=True,
    )
    db_session.add(api_key)
    await db_session.commit()
    await db_session.refresh(api_key)

    # --- 2. patch LiteLLMService.acompletion ---------------------------
    with patch.object(LiteLLMService, "acompletion", _fake_acompletion):
        # --- 3. POST a 12k-token request ------------------------------
        resp = await client.post(
            "/v1/chat/completions",
            json={
                "model": "gpt-4o-mini",
                "messages": [{"role": "user", "content": PROMPT_TEXT}],
            },
            headers={"Authorization": f"Bearer {raw_key}"},
        )

    # --- 4. response-level assertions ----------------------------------
    assert resp.status_code == 200, f"non-200: {resp.text}"
    assert resp.headers.get("X-Tokenpilot-Cache") == "MISS", (
        f"expected MISS, got {resp.headers.get('X-Tokenpilot-Cache')!r}"
    )
    assert resp.headers.get("X-Tokenpilot-Compression-Applied") == "1", (
        f"compression header missing or != 1: "
        f"{resp.headers.get('X-Tokenpilot-Compression-Applied')!r}"
    )

    before = int(resp.headers["X-Tokenpilot-Compression-Tokens-Before"])
    after = int(resp.headers["X-Tokenpilot-Compression-Tokens-After"])
    assert before > 0, "tokens-before must be > 0"
    assert after > 0, "tokens-after must be > 0"
    assert before > after, (
        f"expected before ({before}) > after ({after}); compression did not reduce tokens"
    )

    savings = float(resp.headers["X-Tokenpilot-Compression-Savings-USD"])
    assert savings > 0.0, f"savings must be > 0 USD (got {savings})"

    # --- 5. DB-level assertions -----------------------------------------
    result = await db_session.execute(
        select(Request).where(Request.api_key_id == api_key.id)
    )
    row = result.scalar_one()
    assert row.compression_applied is True, "row.compression_applied must be True"
    assert row.compression_input_tokens_before == before, (
        f"row.compression_input_tokens_before={row.compression_input_tokens_before} "
        f"!= header before={before}"
    )
    assert row.compression_input_tokens_after == after, (
        f"row.compression_input_tokens_after={row.compression_input_tokens_after} "
        f"!= header after={after}"
    )
    assert row.savings_compression_usd > Decimal("0"), (
        f"row.savings_compression_usd must be > 0, got {row.savings_compression_usd}"
    )

    # Sanity: the cost columns are also populated, so the whole
    # Phase 4 → request_logger path is exercised end-to-end.
    assert row.cost_total_usd is not None
    assert row.cost_baseline_usd is not None
    assert row.status == "success"
    assert row.model_used == "gpt-4o-mini"
    assert row.input_tokens == 200
