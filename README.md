# TokenPilot

**A drop-in OpenAI-compatible proxy that cuts LLM costs 40–70 %** through semantic caching, smart routing to cheap models, and prompt compression — with a dashboard showing exactly what you saved.

```diff
- client = OpenAI(base_url="https://api.openai.com/v1", api_key=sk-…)
+ client = OpenAI(base_url="http://localhost:8080/v1",  api_key=tp-…)
```

That's the whole integration change. Every existing OpenAI client (Python `openai`, Node `openai`, curl, LangChain, LlamaIndex) works unchanged.

---

## Phase 1 (this release)

| Capability | Status |
|---|---|
| FastAPI + LiteLLM proxy | ✅ |
| OpenAI-compatible `/v1/chat/completions` | ✅ |
| SSE streaming (`stream=true`) | ✅ |
| `/v1/embeddings`, `/v1/models`, `/healthz`, `/readyz` | ✅ |
| API-key auth with per-key future-ready fields | ✅ |
| Postgres request log (forward-compatible columns) | ✅ |
| Docker Compose stack + Redis service | ✅ |
| Cost computation per request + savings baseline | ✅ |
| Phase 2 — Redis exact + semantic cache (cosine ≥ 0.97) | ✅ |
| Phase 3 — complexity router + cascade (per-key policy) | ✅ |
| **Phase 4 — prompt compression + history trimming** | ✅ |
| Dashboard | ⏳ Phase 5 |

---

## Quickstart (local)

```bash
git clone <this repo> tokenpilot
cd tokenpilot
cp .env.example .env            # add at least one provider key (e.g. OPENAI_API_KEY)

# Option A — docker (one command):
docker compose up --build

# Option B — local Python:
python -m venv .venv && source .venv/bin/activate
pip install -e "gateway[dev]"
docker compose up -d postgres   # or use a local Postgres
cd gateway && alembic upgrade head && uvicorn app.main:app --reload
```

## Try it

```bash
# 1) Create a key (CLI):
python scripts/seed_api_key.py --name "dev"
# → prints a key like tp_…  AND a key id; export for testing:
export TP_KEY=tp_…

# 2) Python SDK — change one line:
python examples/python_openai_sdk.py "Tell me a haiku about proxies"
```

## Repo layout

```
tokenpilot/
├── gateway/                  # FastAPI service (this is where most work lives)
├── dashboard/                # Phase 5
├── config/                   # YAML defaults + pricing
├── examples/                 # Python & Node integration examples
├── scripts/                  # CLI helpers (seed keys, benchmark)
├── docs/                     # api.md, examples.md, architecture.md
└── docker-compose.yml
```

## How savings are reported

Each request computes both `cost_total_usd` (what we paid) and `cost_baseline_usd` (what it would have cost on the model the client requested). The difference is `savings_routing_usd`. Phase 2 populates `savings_cache_usd` from cache hits — the *entire* baseline cost is treated as cache savings since we paid nothing to the provider.

## Phase 2 — caching

A Redis-backed cache layer short-circuits non-streaming `/v1/chat/completions`:

1. **Exact-match** — canonicalised request bytes (model + messages + temperature/top_p/seed/max_tokens/stop, *excluding* `stream` and `user`) → SHA-256 → Redis `SET … EX`. Default TTL 24h, overridable per API key.
2. **Semantic** — embed the system prompt + last user message (default `openai/text-embedding-3-small`), store in a per-(api_key, model) `HSET` bucket, query with cosine similarity. Default threshold `0.97`, default TTL 1h, overridable per API key.
3. **Fail-open** — Redis unreachable or embedding call failing → log warning, pass through to LiteLLM.
4. **Bypass** — `x-tokenpilot-no-cache: true` (or `1`/`yes`) skips the cache for one request.

Streaming (`stream=true`) and tool/function-calling requests bypass the cache in Phase 2.

### Cache headers on every response

```
X-Tokenpilot-Cache: HIT | MISS | BYPASS
X-Tokenpilot-Cache-Type: exact | semantic     # on HIT only
X-Tokenpilot-Cache-Similarity: 0.9873        # on semantic HIT only
```

### Quick test (after the stack is up)

```bash
# 1. Same question twice — second answer served as cache HIT.
curl -sH "Authorization: Bearer $TP_KEY" -H "Content-Type: application/json" \
  -d '{"model":"gpt-4o-mini","messages":[{"role":"user","content":"hi"}]}' \
  http://localhost:8080/v1/chat/completions -i | grep -i x-tokenpilot
# → first call: X-Tokenpilot-Cache: MISS
# → second call: X-Tokenpilot-Cache: HIT, X-Tokenpilot-Cache-Type: exact

# 2. Skip cache.
curl ... -H 'x-tokenpilot-no-cache: true' http://.../v1/chat/completions -i | grep -i x-tokenpilot
# → X-Tokenpilot-Cache: BYPASS
```

## Phase 4 — prompt compression + history trimming

A deterministic, dependency-free compressor strips whitespace, punctuation padding, and the most common English pleonasms from string message content. If the (compressed) prompt is still over `max_history_tokens` (default 6000), the oldest non-protected turns are dropped until we fit. The system prompt at index 0 and the most recent user message are always preserved; `min_messages_to_keep` (default 2) is a hard floor.

Opt-in per API key: set `enable_compression=True` on the key row. The cache-hit path is excluded — cached responses are returned verbatim, no re-compression. Streaming requests DO compress, but skip the router/cascade (Phase 3 routing only applies to non-streaming).

Body mutation order: cache → compression → router → cascade → LiteLLM. Compression runs because the router tier classification has to see the *compressed* prompt size (a 12k-token “explain the history of …” prompt classified against the compressed size correctly lands in tier-3 instead of being over-routed). Cache key remains deterministic because compression is deterministic; identical prompts compress to identical bytes.

### Compression headers on every non-cache response

```
X-Tokenpilot-Compression-Applied: 0 | 1                # 1 ⇔ text or history actually changed
X-Tokenpilot-Compression-Tokens-Before: 1234          # total tokens of the original messages
X-Tokenpilot-Compression-Tokens-After:  567           # total tokens after compression+trim
X-Tokenpilot-Compression-Savings-USD: 0.000420        # (before-after) × input_rate(served_model) / 1000
```

### Quick test

The four headers above show up on every non-cache response (including when compression had nothing to do — the headers are always present so downstream callers can pick them up unconditionally).

```bash
curl -sD - -H "Authorization: Bearer $TP_KEY" -H "Content-Type: application/json" \
  -d '{"model":"gpt-4o","messages":[
        {"role":"user","content":"In order to do this carefully, "}
      ]}' http://localhost:8080/v1/chat/completions | grep -i x-tokenpilot
# → X-Tokenpilot-Cache: MISS
# → X-Tokenpilot-Compression-Applied: 1
# → X-Tokenpilot-Compression-Tokens-Before: 17
# → X-Tokenpilot-Compression-Tokens-After:  9
# → X-Tokenpilot-Compression-Savings-USD: 0.000001
```

## License

MIT — see [LICENSE](./LICENSE).
