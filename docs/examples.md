# TokenPilot — Example walkthroughs

> Full source for the snippets below lives in `/examples`.

## 1. Python (3 lines to integrate)

```bash
pip install openai
export TOKENPILOT_API_KEY="tp_…"
python examples/python_openai_sdk.py "Tell me a haiku about proxies"
```

The full script is:

```python
from openai import OpenAI

client = OpenAI(
    base_url="http://localhost:8080/v1",
    api_key="tp_…",
)

stream = client.chat.completions.create(
    model="gpt-4o-mini",  # or any supported model
    messages=[{"role": "user", "content": "Hello"}],
    stream=True,
)
for chunk in stream:
    for choice in chunk.choices:
        if choice.delta.content:
            print(choice.delta.content, end="", flush=True)
```

## 2. Node / TypeScript

```bash
npm install openai
export TOKENPILOT_API_KEY="tp_…"
node examples/node_openai_sdk.js "Explain JWTs in 3 sentences"
```

The full script is:

```javascript
import OpenAI from "openai";

const client = new OpenAI({
  baseURL: "http://localhost:8080/v1",
  apiKey: "tp_…",
});

const stream = await client.chat.completions.create({
  model: "gpt-4o-mini",
  messages: [{ role: "user", content: "Hello" }],
  stream: true,
});

for await (const chunk of stream) {
  for (const choice of chunk.choices ?? []) {
    if (choice.delta?.content) process.stdout.write(choice.delta.content);
  }
}
```

## 3. curl — non-streaming

```bash
curl -sS -X POST http://localhost:8080/v1/chat/completions \
  -H "Authorization: Bearer $TOKENPILOT_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{
    "model": "gpt-4o-mini",
    "messages": [{"role":"user","content":"Say hi in exactly 5 words"}]
  }'
```

## 4. curl — streaming (`text/event-stream`)

```bash
curl -N -X POST http://localhost:8080/v1/chat/completions \
  -H "Authorization: Bearer $TOKENPILOT_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{
    "model": "gpt-4o-mini",
    "stream": true,
    "messages": [{"role":"user","content":"hi"}]
  }'

# Expected last two events:
# data: {"id":"chatcmpl-...","object":"chat.completion.chunk", ... "delta":{} }\n\n
# data: [DONE]\n\n
```

## 5. Embeddings

```bash
curl -sS -X POST http://localhost:8080/v1/embeddings \
  -H "Authorization: Bearer $TOKENPILOT_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{
    "model": "text-embedding-3-small",
    "input": ["the quick brown fox", "and the lazy dog"]
  }'
```

## 6. Inspect a request row

```bash
psql "$DATABASE_URL" -c "
  select created_at, model_requested, model_used, status,
         input_tokens, output_tokens,
         cost_total_usd, cost_baseline_usd, savings_routing_usd
  from requests
  order by created_at desc
  limit 10;"
```

In Phase 5 this same query becomes a dashboard chart.
