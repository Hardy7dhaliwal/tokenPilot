"""Mutable accumulator for streaming request stats.

A single instance is shared between the async generator (which updates fields as
chunks arrive and the stream ends or is cancelled) and the ``BackgroundTask``
that inserts the log row after the response is fully sent.
"""
from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field


@dataclass
class RequestStats:
    """Live stats for a single gateway-served request.

    Fields default to safe neutral values; the streaming generator and the
    background log task read and write this object.
    """

    request_id: uuid.UUID = field(default_factory=uuid.uuid4)
    api_key_id: uuid.UUID | None = None
    client_request_id: str | None = None
    endpoint: str = "chat.completions"

    model_requested: str = ""
    model_used: str = ""
    provider: str = ""

    status: str = "pending"
    error_code: str | None = None
    error_message: str | None = None

    input_tokens: int | None = None
    output_tokens: int | None = None

    started_at: float = field(default_factory=time.perf_counter)
    latency_ms: int | None = None

    request_ip: str | None = None
    user_agent: str | None = None

    # Streaming-only: list of every LiteLLM chunk the generator saw.
    # Used by the background logger to extract usage info when
    # ``stream_options={"include_usage": true}`` doesn't surface it.
    chunks: list = field(default_factory=list)

    def finalize_latency(self) -> None:
        """Capture latency at the moment the stream ends (or is cancelled)."""
        self.latency_ms = int((time.perf_counter() - self.started_at) * 1000)
