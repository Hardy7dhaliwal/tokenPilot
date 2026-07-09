"""POST /v1/embeddings — proxy through LiteLLM, log row, return OpenAI-shaped JSON."""
from __future__ import annotations

import time

from fastapi import APIRouter, HTTPException, Request, status
from fastapi.responses import JSONResponse

from app.api.deps import APIKeyDep, SessionDep, get_request_ip
from app.core.logging import get_logger
from app.schemas.embeddings import EmbeddingRequest
from app.services.litellm_service import get_litellm_service
from app.services.providers import infer_provider
from app.services.request_logger import RequestLogger
from app.utils.streaming import attr_or_key

router = APIRouter()
log = get_logger(__name__)


@router.post("/embeddings")
async def embeddings(
    body: EmbeddingRequest,
    request: Request,
    api_key: APIKeyDep,
    session: SessionDep,
):
    """Return OpenAI-shaped embeddings by delegating to LiteLLM."""
    started_at = time.perf_counter()
    client_request_id = request.headers.get("x-request-id")
    request_ip = get_request_ip(request)
    user_agent = request.headers.get("user-agent")

    service = get_litellm_service()
    inputs = body.input if isinstance(body.input, list) else [body.input]

    try:
        response = await service.aembedding(
            model=body.model,
            input=inputs,
            encoding_format=body.encoding_format or "float",
            user=body.user,
        )
    except Exception as exc:
        log.warning("embedding_error", model=body.model, error=str(exc))
        await RequestLogger(session).log_request(
            api_key_id=api_key.id,
            client_request_id=client_request_id,
            endpoint="embeddings",
            model_requested=body.model,
            model_used=str(body.model),
            provider=infer_provider(body.model),
            status="error",
            input_tokens=None,
            output_tokens=None,
            latency_ms=int((time.perf_counter() - started_at) * 1000),
            request_ip=request_ip,
            user_agent=user_agent,
            error_code=type(exc).__name__,
            error_message=str(exc)[:500],
        )
        # Commit NOW: the HTTPException below propagates through the
        # ``get_session`` dependency, whose exception branch rolls the
        # session back — without this commit the error row is lost.
        await session.commit()
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Provider error: {exc}",
        ) from exc

    data: list[dict] = []
    usage_obj = attr_or_key(response, "usage", {}) or {}
    prompt_tokens = int(
        attr_or_key(usage_obj, "prompt_tokens", 0)
        or attr_or_key(usage_obj, "total_tokens", 0)
        or 0
    )
    items = attr_or_key(response, "data", []) or []
    for idx, item in enumerate(items):
        emb = attr_or_key(item, "embedding", []) or []
        data.append({"object": "embedding", "embedding": emb, "index": idx})

    # Coerce to str explicitly: ``attr_or_key`` returns ``Any`` and an ORM
    # ``model_used`` column expects ``str``.
    model_used: str = str(attr_or_key(response, "model", body.model) or body.model)
    out = {
        "object": "list",
        "data": data,
        "model": model_used,
        "usage": {
            "prompt_tokens": prompt_tokens,
            "total_tokens": prompt_tokens,
        },
    }
    provider = infer_provider(model_used)

    await RequestLogger(session).log_request(
        api_key_id=api_key.id,
        client_request_id=client_request_id,
        endpoint="embeddings",
        model_requested=body.model,
        model_used=model_used,
        provider=provider,
        status="success",
        input_tokens=prompt_tokens,
        output_tokens=None,
        latency_ms=int((time.perf_counter() - started_at) * 1000),
        request_ip=request_ip,
        user_agent=user_agent,
    )
    return JSONResponse(out)
