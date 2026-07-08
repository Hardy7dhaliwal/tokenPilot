"""OpenAI-shaped request and response models for ``/v1/chat/completions``."""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

Role = Literal["system", "user", "assistant", "tool", "function"]


class ChatMessage(BaseModel):
    """One message in the chat. ``content`` accepts both str and structured parts."""

    model_config = ConfigDict(extra="allow")
    role: Role
    content: Any
    name: str | None = None


class ChatCompletionRequest(BaseModel):
    """Subset of OpenAI ChatCompletionCreateParams accepted for proxying.

    Unknown fields (``tools``, ``tool_choice``, ``response_format``, …) are passed
    through to LiteLLM thanks to ``extra="allow"``.
    """

    model_config = ConfigDict(extra="allow")
    model: str
    messages: list[ChatMessage]
    temperature: float | None = None
    top_p: float | None = None
    n: int | None = 1
    stream: bool | None = False
    stop: Any | None = None
    max_tokens: int | None = None
    presence_penalty: float | None = None
    frequency_penalty: float | None = None
    user: str | None = None
    seed: int | None = None


class Usage(BaseModel):
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0


class ChatCompletionChoice(BaseModel):
    index: int = 0
    message: ChatMessage
    finish_reason: str | None = None


class ChatCompletionResponse(BaseModel):
    id: str
    object: str = "chat.completion"
    created: int
    model: str
    choices: list[ChatCompletionChoice]
    usage: Usage
    system_fingerprint: str | None = None
