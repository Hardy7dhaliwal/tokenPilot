"""Shared test fixtures.

Two modes:

- **No-Postgres mode**: Unit tests (test_security, test_pricing, test_streaming
  helpers) run without any database. They use ``AppSettings`` with the default
  DATABASE_URL but never open a session.

- **Postgres mode**: Integration tests (``test_auth``, ``test_chat_completions``,
  ``test_streaming_endpoint``, ``test_embeddings``, ``test_request_logging``)
  need a running Postgres at ``TEST_PG_HOST:TEST_PG_PORT`` (default
  ``localhost:5432`` with the credentials set in :mod:`app.core.config`).

  If Postgres is unreachable the integration tests are skipped with a clear
  message. To run them locally: ``docker compose up -d postgres``.

Test env wiring happens *before* importing any app module because
:class:`app.core.config.AppSettings` reads env vars at construction.
"""
from __future__ import annotations

import os
import socket

# --- Must come before any app import ---
os.environ.setdefault(
    "DATABASE_URL",
    "postgresql+asyncpg://tokenpilot:tokenpilot@localhost:5432/tokenpilot_test",
)
os.environ.setdefault(
    "DATABASE_URL_SYNC",
    "postgresql+psycopg2://tokenpilot:tokenpilot@localhost:5432/tokenpilot_test",
)
os.environ.setdefault("LOG_LEVEL", "WARNING")

import uuid
from collections.abc import AsyncIterator
from typing import Any

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import NullPool

from app.core.config import reload_settings
from app.core.security import generate_api_key
from app.db.base import Base
from app.db.session import get_session

# ---------------------------------------------------------------------------
# Postgres reachability + skip helper
# ---------------------------------------------------------------------------


def _postgres_host() -> tuple[str, int]:
    return (
        os.environ.get("TEST_PG_HOST", "localhost"),
        int(os.environ.get("TEST_PG_PORT", "5432")),
    )


def postgres_available() -> bool:
    host, port = _postgres_host()
    try:
        with socket.create_connection((host, port), timeout=1):
            return True
    except OSError:
        return False


PG_AVAILABLE = postgres_available()
needs_postgres = pytest.mark.skipif(
    not PG_AVAILABLE,
    reason="Postgres not reachable; start it via `docker compose up -d postgres`.",
)


# ---------------------------------------------------------------------------
# DB fixtures (only used by integration tests)
# ---------------------------------------------------------------------------


@pytest_asyncio.fixture
async def engine():
    """A fresh async engine with schema reset between tests."""
    # The app's module-level engine (used by background loggers via
    # ``async_session_factory``) pools connections bound to whichever event
    # loop last used them. Each test runs in its own loop, so stale pooled
    # connections from a previous test raise on reuse — dispose them here,
    # inside THIS test's loop, before any DB work happens.
    from app.db.session import async_engine as shared_engine

    await shared_engine.dispose()

    settings = reload_settings().app
    eng = create_async_engine(settings.database_url, poolclass=NullPool)
    async with eng.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)
    try:
        yield eng
    finally:
        async with eng.begin() as conn:
            await conn.run_sync(Base.metadata.drop_all)
        await eng.dispose()


@pytest_asyncio.fixture
async def db_session(engine) -> AsyncIterator[AsyncSession]:
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        yield session


@pytest_asyncio.fixture
async def app_with_db(engine):
    """A FastAPI app instance whose ``get_session`` returns sessions from
    the test engine. Tests that hit ``/v1`` go through this fixture.
    """
    from app.main import create_app

    test_factory = async_sessionmaker(engine, expire_on_commit=False)

    async def override_get_session() -> AsyncIterator[AsyncSession]:
        async with test_factory() as session:
            try:
                yield session
                await session.commit()
            except Exception:
                await session.rollback()
                raise

    application = create_app()
    application.dependency_overrides[get_session] = override_get_session
    yield application
    application.dependency_overrides.clear()


@pytest_asyncio.fixture
async def client(app_with_db) -> AsyncIterator[AsyncClient]:
    transport = ASGITransport(app=app_with_db)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac


# ---------------------------------------------------------------------------
# API-key fixture helpers
# ---------------------------------------------------------------------------


@pytest.fixture
def new_api_key() -> tuple[Any, str, str, str]:
    """Generate key material. Returns ``(raw_key, key_hash, key_prefix)``."""
    raw, hsh, prefix = generate_api_key()
    return raw, hsh, prefix


# ---------------------------------------------------------------------------
# Fake LiteLLM response builders
# ---------------------------------------------------------------------------


class _AttrDict:
    """Minimal object/dict dual-stand-in for LiteLLM response objects."""

    def __init__(self, **kwargs: Any) -> None:
        for k, v in kwargs.items():
            setattr(self, k, v)

    def get(self, key: str, default: Any = None) -> Any:
        return getattr(self, key, default)

    def __getitem__(self, key: str) -> Any:
        return getattr(self, key)

    def model_dump(self, exclude_none: bool = False) -> dict[str, Any]:
        # Recursive: nested _AttrDicts (choices, usage, message) must become
        # plain dicts or JSONResponse fails with "not JSON serializable".
        d = _to_plain(self)
        if exclude_none:
            d = {k: v for k, v in d.items() if v is not None}
        return d


def _to_plain(obj: Any) -> Any:
    """Recursively convert ``_AttrDict`` trees into plain dicts / lists."""
    if isinstance(obj, _AttrDict):
        return {
            k: _to_plain(v) for k, v in vars(obj).items() if not k.startswith("_")
        }
    if isinstance(obj, list):
        return [_to_plain(x) for x in obj]
    if isinstance(obj, dict):
        return {k: _to_plain(v) for k, v in obj.items()}
    return obj


def make_chat_response(
    *,
    content: str = "Hello!",
    model: str = "gpt-4o-mini",
    prompt_tokens: int = 5,
    completion_tokens: int | None = None,
    completion_id: str | None = None,
) -> _AttrDict:
    return _AttrDict(
        id=completion_id or f"chatcmpl-{uuid.uuid4().hex[:12]}",
        object="chat.completion",
        created=1234567890,
        model=model,
        choices=[
            _AttrDict(
                index=0,
                message=_AttrDict(role="assistant", content=content),
                finish_reason="stop",
            )
        ],
        usage=_AttrDict(
            prompt_tokens=prompt_tokens,
            completion_tokens=(
                completion_tokens if completion_tokens is not None else _approx_tokens(content)
            ),
            total_tokens=(prompt_tokens or 0) + (
                completion_tokens if completion_tokens is not None else _approx_tokens(content)
            ),
        ),
    )


def make_chunk(
    *,
    content: str | None = None,
    role: str | None = None,
    finish_reason: str | None = None,
    usage: _AttrDict | None = None,
) -> _AttrDict:
    return _AttrDict(
        id="chatcmpl-stream",
        object="chat.completion.chunk",
        created=1234567890,
        model="gpt-4o-mini",
        choices=[
            _AttrDict(
                index=0,
                delta=_AttrDict(role=role, content=content),
                finish_reason=finish_reason,
            )
        ]
        if (content is not None or role is not None or finish_reason is not None)
        else [],
        usage=usage,
    )


def make_embedding_response(
    *,
    embeddings: list[list[float]],
    prompt_tokens: int = 4,
    model: str = "text-embedding-3-small",
) -> _AttrDict:
    return _AttrDict(
        object="list",
        data=[
            _AttrDict(object="embedding", embedding=e, index=i)
            for i, e in enumerate(embeddings)
        ],
        model=model,
        usage=_AttrDict(prompt_tokens=prompt_tokens, total_tokens=prompt_tokens),
    )


def _approx_tokens(text: str) -> int:
    return max(1, len(text.split()))


async def aiter_chunks(chunks: list[_AttrDict]) -> AsyncIterator[_AttrDict]:
    """Yield chunks with a tiny pause to mimic streaming."""
    for c in chunks:
        yield c


# LiteLLM globals are configured once in ``app.services.litellm_service`` at
# import time. Tests that need different values can use ``monkeypatch.setattr``
# on the LiteLLM module directly; no autouse fixture is needed.
