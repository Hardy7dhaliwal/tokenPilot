"""Example: drop-in OpenAI compatibility.

The only change from a normal OpenAI client is the base_url and api_key:
the rest of the SDK works unchanged, including streaming.
"""
from __future__ import annotations

import os
import sys

from openai import OpenAI


def main() -> None:
    # TokenPilot URL (default gateway port).
    base_url = os.environ.get("TOKENPILOT_BASE_URL", "http://localhost:8080/v1")
    api_key = os.environ.get("TOKENPILOT_API_KEY") or os.environ.get("TP_KEY")
    if not api_key:
        print("Set TOKENPILOT_API_KEY (or TP_KEY) in env. Get one with scripts/seed_api_key.py.")
        sys.exit(1)

    client = OpenAI(base_url=base_url, api_key=api_key)

    prompt = sys.argv[1] if len(sys.argv) > 1 else "Tell me a haiku about proxies"
    print(f"\nPrompt: {prompt}\n")
    print("Response:")
    print("-" * 60)

    stream = client.chat.completions.create(
        model="gpt-4o-mini",  # or "claude-3-5-haiku-latest", "ollama/llama3.1", ...
        messages=[{"role": "user", "content": prompt}],
        stream=True,
    )
    for chunk in stream:
        for choice in chunk.choices:
            if choice.delta.content:
                print(choice.delta.content, end="", flush=True)
    print("\n" + "-" * 60)


if __name__ == "__main__":
    main()
