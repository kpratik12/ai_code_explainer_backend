"""The LLM provider protocol and the value types passed across it."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Literal, Protocol


@dataclass(frozen=True, slots=True)
class ModelSpec:
    """A model chosen from the registry."""

    id: str
    max_output_tokens: int


@dataclass(frozen=True, slots=True)
class ChatMessage:
    """One non-system chat message."""

    role: Literal["user", "assistant"]
    content: str


@dataclass(frozen=True, slots=True)
class JsonSchemaSpec:
    """A strict JSON schema for structured output."""

    name: str
    json_schema: Mapping[str, object]


@dataclass(frozen=True, slots=True)
class RateLimitSnapshot:
    """Rate-limit state reported by the provider for one model."""

    remaining_requests: int | None = None
    remaining_tokens: int | None = None
    reset_requests_s: float | None = None
    reset_tokens_s: float | None = None
    retry_after_s: float | None = None


@dataclass(frozen=True, slots=True)
class StructuredResult:
    """Raw structured-output content plus usage. `content` is unvalidated JSON text."""

    content: str
    model: str
    input_tokens: int
    output_tokens: int
    latency_ms: int
    rate_limit: RateLimitSnapshot = field(default_factory=RateLimitSnapshot)


class LLMProvider(Protocol):
    """Structured-output chat completion. Implementations raise `UpstreamLLMError` subclasses."""

    async def complete_structured(
        self,
        *,
        system: str,
        messages: Sequence[ChatMessage],
        schema: JsonSchemaSpec,
        model: ModelSpec,
        max_tokens: int,
        temperature: float,
    ) -> StructuredResult:
        """Return the model's JSON output for `schema`."""
        ...
