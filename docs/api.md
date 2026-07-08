# TokenPilot — API reference (Phase 1)

TokenPilot proxies OpenAI's surface area. Existing OpenAI clients work unchanged. Endpoints below are hosted at `http://<host>:<APP_PORT>/v1`.

## Auth

Every request needs an API key in **either**:

```
Authorization: Bearer <key>
```

or

```
x-tokenpilot-key: <key>
```

Keys are sha256-hashed in the database. The raw key is shown exactly once when created. Missing or invalid keys return **401**.

> Keys are managed in Phase 5. For Phase 1, use `scripts/seed_api_key.py`.

## POST `/v1/chat/completions`

OpenAI-compatible chat completion endpoint.

### Request body (subset shown)

| Field | Type | Notes |
|---|---|---|
| `model` | string | e.g. `"gpt-4o-mini"`, `"claude-3-5-haiku-latest"`, `"ollama/llama3.1"` |
| `messages` | array | OpenAI-shaped list of `{role, content}` |
| `stream` | boolean | If `true`, response is SSE |
| `temperature`, `top_p`, `max_tokens`, `stop`, `seed`, `user`, `tools`, `response_format`, `tool_choice` | | Forwarded to LiteLLM verbatim |

Unsupported fields pass through to LiteLLM (`extra="allow"`).

### Headers honoured

| Header | Effect |
|---|---|
| `Authorization: Bearer …` | Required (or `x-tokenpilot-key`) |
| `x-request-id` | Echoed into `requests.client_request_id` for log correlation |
| `x-tokenpilot-no-cache` | Reserved for Phase 2 |

### Response

Non-streaming: standard OpenAI JSON with `choices`, `usage`.
Streaming: `text/event-stream` of `data: {…}\n\n` chunks, ending `data: [DONE]\n\n`.

### Status codes

| Code | When |
|---|---|
| `200` | Success (including streaming) |
| `401` | Missing/invalid/revoked key |
| `422` | Body validation failure |
| `502` | Upstream provider error |

## POST `/v1/embeddings`

OpenAI-compatible embeddings endpoint. Non-streaming only.

```json
{
  "model": "text-embedding-3-small",
  "input": "string or array of strings",
  "encoding_format": "float"
}
```

## GET `/v1/models`

Returns the static list from `config/pricing.yaml`. Will become dynamic in Phase 5.

## GET `/healthz`

Always 200 if process is alive.

## GET `/readyz`

Returns 200 only when the database connection succeeds; otherwise 503. Suitable for Kubernetes readiness probes.

## Error envelope

Phase 1 uses FastAPI's default `{ "detail": "…" }`. We'll standardize on `{ "error": { "message", "type", "code" } }` in Phase 6.
