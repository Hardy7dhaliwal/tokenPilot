"""FastAPI application entrypoint.

Run locally with::

    uvicorn app.main:app --reload

Compose boots ``alembic upgrade head`` then ``uvicorn app.main:app``.
"""
from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app import __version__
from app.api.v1 import analytics as analytics_v1
from app.api.v1 import chat as chat_v1
from app.api.v1 import embeddings as embeddings_v1
from app.api.v1 import health as health_v1
from app.api.v1 import models as models_v1
from app.core.config import get_settings
from app.core.logging import configure_logging
from app.services.cache_service import close_cache_service


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    configure_logging(settings.app.log_level)
    try:
        yield
    finally:
        # Graceful shutdown: close the Redis connection pool if it was opened.
        await close_cache_service()


def create_app() -> FastAPI:
    settings = get_settings()
    configure_logging(settings.app.log_level)

    app = FastAPI(
        title="TokenPilot",
        version=__version__,
        description="OpenAI-compatible LLM gateway with semantic caching, "
        "smart routing, and prompt compression.",
        lifespan=lifespan,
    )

    # CORS: the Next.js dashboard runs on a different origin (default
    # localhost:3000) than the gateway (8080). The dashboard is a
    # static SPA that authenticates with the user's own ``tp_…`` API key
    # via ``Authorization: Bearer …``; we don't use cookies, so
    # ``allow_credentials`` stays False.
    dashboard_origins = [
        o.strip()
        for o in settings.yaml.get("dashboard", {}).get(
            "cors_origins",
            ["http://localhost:3000"],
        )
        if o.strip()
    ]
    if dashboard_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=dashboard_origins,
            allow_credentials=False,
            allow_methods=["GET", "POST", "OPTIONS"],
            allow_headers=["*"],
        )

    app.include_router(health_v1.router, tags=["health"])
    app.include_router(chat_v1.router, prefix="/v1", tags=["chat"])
    app.include_router(embeddings_v1.router, prefix="/v1", tags=["embeddings"])
    app.include_router(models_v1.router, prefix="/v1", tags=["models"])
    app.include_router(analytics_v1.router, prefix="/v1/analytics", tags=["analytics"])

    return app


# uvicorn target: ``uvicorn app.main:app``
app = create_app()
