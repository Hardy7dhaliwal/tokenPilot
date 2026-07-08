# TokenPilot Architecture

## High level

```
┌──────────┐    1. POST /v1/chat/completions     ┌──────────────────────────────┐
│  client  │ ─────────────────────────────────▶ │  TokenPilot gateway (8080)   │
│ (any OAI │   Authorization: Bearer tp_…       │  ┌────────────────────────┐  │
│  SDK)    │ ◀──── SSE stream of OpenAI chunks ─ │  │ FastAPI + LiteLLM      │  │
└──────────┘                                     │  └────────────────────────┘  │
                                                 │  ┌────────────────────────┐  │
                                                 │  │ Auth → log → call     │  │
                                                 │  └────────────────────────┘  │
                                                 └──┬──────────┬──────────┬─────┘
                                                    │          │          │
                                              ┌─────▼──┐  ┌────▼────┐ ┌───▼────┐
                                              │Postgres│  │ LiteLLM │ │ Redis  │
                                              │  log   │  │ → prov. │ │ (P2)   │
                                              └────────┘  └─────────┘ └────────┘
```

## Phase 1 request flow (current)

```
HTTP request
   │
   ▼
Auth middleware (deps.get_current_api_key)
   │  • bearer / x-tokenpilot-key
   │  • sha256 hash → APIKey row lookup
   │  • 401 on missing/invalid/revoked
   ▼
Endpoint handler (api/v1/chat.py)
   │
   ├─ if stream=false:
   │     1. litellm.completion(...)
   │     2. RequestLogger.log_request(...)
   │     3. return OpenAI-shaped JSON
   │
   └─ if stream=true:
         1. StreamingResponse(async generator)
            for each chunk: chunk_to_stream_dict → SSE bytes "data: {...}\n\n"
         2. finally: log row with final usage + latency
            + yield "data: [DONE]\n\n"
```

## Phase 1 → Phase 4 evolution

| Phase | Adds | Notes |
|---|---|---|
| 1 | Proxy + DB log | (this PR) |
| 2 | Redis exact + semantic cache | short-circuits via cache hits before LiteLLM call |
| 3 | Complexity router + cascade | replaces "model_requested → provider" with "tier→model_group" |
| 4 | Prompt compression + history trimming | runs between auth and router |

Phases 2–4 only add *layers* between auth and the LiteLLM call. Endpoint signatures stay identical, so the public API is stable.

## Schema forward-compatibility

The `requests` table carries nullable columns for cache (`cache_hit`, `cache_type`, `cache_similarity`), routing (`routing_tier`, `routing_reasoning`, `cascade_*`), and compression (`compression_*`). Phase 2–4 reads/writes those columns with no migration.

## Cost model

```
cost_total_usd     = price(model_used) × tokens
cost_baseline_usd  = price(model_requested) × tokens
savings_routing_usd = max(0, baseline − total)
```

When the cache returns a stored response, both `cost_total_usd` and tokens are 0 but `cost_baseline_usd` is what the call *would* have cost → that entire delta lands in `savings_cache_usd`.

## Failure modes

- **Provider error** → log row with `status='error'`, return 502.
- **Provider timeout** → same as above; client can retry.
- **DB unreachable** → fail `/readyz`; chat still works in `MEM_MODE` (Phase 7+ if needed).
- **Stream client disconnect** → async generator `finally` still runs and inserts the log row.
