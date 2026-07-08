"""FastAPI dependencies: auth, request metadata, settings accessors."""
from __future__ import annotations

from typing import Annotated

from fastapi import Depends, Header, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import hash_api_key
from app.db.models import APIKey
from app.db.session import get_session

SessionDep = Annotated[AsyncSession, Depends(get_session)]


async def get_current_api_key(
    session: SessionDep,
    authorization: Annotated[str | None, Header()] = None,
    x_tokenpilot_key: Annotated[str | None, Header()] = None,
) -> APIKey:
    """Resolve and validate the caller's API key.

    Accepts ``Authorization: Bearer <key>`` (OpenAI-style) or the
    ``x-tokenpilot-key`` header. Returns 401 on missing, malformed, unknown,
    inactive, or revoked keys.
    """
    raw: str | None = None
    if authorization:
        scheme, _, value = authorization.partition(" ")
        if scheme.lower() == "bearer" and value.strip():
            raw = value.strip()
    if raw is None and x_tokenpilot_key:
        raw = x_tokenpilot_key.strip()

    if not raw:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing API key.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    key_hash = hash_api_key(raw)
    result = await session.execute(
        select(APIKey).where(
            APIKey.key_hash == key_hash,
            APIKey.is_active.is_(True),
            APIKey.revoked_at.is_(None),
        )
    )
    key = result.scalar_one_or_none()
    if key is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or revoked API key.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return key


APIKeyDep = Annotated[APIKey, Depends(get_current_api_key)]


def get_request_ip(request: Request) -> str | None:
    """Best-effort client IP: prefer ``X-Forwarded-For`` first hop."""
    ff = request.headers.get("x-forwarded-for")
    if ff:
        return ff.split(",")[0].strip()[:64]
    if request.client and request.client.host:
        return request.client.host
    return None
