"""Health and readiness endpoints."""
from __future__ import annotations

from fastapi import APIRouter, Response, status
from sqlalchemy import text

from app.db.session import async_session_factory

router = APIRouter()


@router.get("/healthz")
def healthz() -> dict[str, str]:
    """Process liveness: always 200 if we're running."""
    return {"status": "ok"}


@router.get("/readyz")
async def readyz(response: Response) -> dict[str, str]:
    """Readiness: 200 if the database is reachable, 503 otherwise."""
    try:
        async with async_session_factory() as session:
            await session.execute(text("SELECT 1"))
    except Exception:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        return {"status": "notready", "reason": "database unreachable"}
    return {"status": "ready"}
