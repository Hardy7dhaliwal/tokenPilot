// Example: drop-in OpenAI compatibility from Node.
//
//     export TOKENPILOT_BASE_URL="http://localhost:8080/v1"
//     export TOKENPILOT_API_KEY="tp_…"
//     node examples/node_openai_sdk.js "Explain JWTs in 3 sentences"
//
// Only `baseURL` and `apiKey` differ from a vanilla `openai` SDK usage.

import OpenAI from "openai";

const baseURL = process.env.TOKENPILOT_BASE_URL ?? "http://localhost:8080/v1";
const apiKey = process.env.TOKENPILOT_API_KEY ?? process.env.TP_KEY;

if (!apiKey) {
  console.error("Set TOKENPILOT_API_KEY (or TP_KEY) in env.");
  process.exit(1);
}

const client = new OpenAI({ baseURL, apiKey });

const prompt = process.argv.slice(2).join(" ") || "Tell me a haiku about proxies";

(async () => {
  console.log(`\nPrompt: ${prompt}\nResponse:\n${"-".repeat(60)}`);

  const stream = await client.chat.completions.create({
    model: "gpt-4o-mini",
    messages: [{ role: "user", content: prompt }],
    stream: true,
  });

  for await (const chunk of stream) {
    for (const choice of chunk.choices ?? []) {
      const delta = choice.delta?.content ?? "";
      if (delta) process.stdout.write(delta);
    }
  }

  console.log(`\n${"-".repeat(60)}`);
})().catch((err) => {
  console.error("TokenPilot request failed:", err);
  process.exit(1);
});
