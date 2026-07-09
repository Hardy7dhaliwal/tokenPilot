"""GET /v1/models — list the models TokenPilot knows about (cheaper than a discovery call)."""
from __future__ import annotations

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from app.api.deps import APIKeyDep
from app.core.pricing import load_pricing

router = APIRouter()


@router.get("/models")
async def list_models(api_key: APIKeyDep) -> JSONResponse:
    pricing = load_pricing()
    models = []
    for model_id, entry in pricing.items():
        provider = entry.get("provider", "unknown")
        models.append(
            {
                "id": model_id,
                "object": "model",
                "owned_by": provider,
            }
        )
    return JSONResponse({"object": "list", "data": models})
