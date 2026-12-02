"""FakeProvider: replays recorded responses. Used by tests and the eval stub; no network."""

import json
from collections import defaultdict, deque
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, JsonValue

from app.core.errors import ModelRateLimitedError, ModelUnavailableError, UpstreamLLMError
from app.llm.provider import (
    ChatMessage,
    JsonSchemaSpec,
    ModelSpec,
    RateLimitSnapshot,
    StructuredResult,
)

ANY_MODEL = "*"
FakeError = Literal["rate_limited", "unavailable", "server_error", "bad_request"]


class FakeResponse(BaseModel):
    """One recorded response: JSON `content`, or an `error` to raise."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    content: JsonValue = None
    error: FakeError | None = None
    retry_after_s: float | None = None
    input_tokens: int = 120
    output_tokens: int = 60
    latency_ms: int = 5

    def raw_content(self) -> str:
        """Content as the provider would return it (JSON text)."""
        if isinstance(self.content, str):
            return self.content
        return json.dumps(self.content)


class Recording(BaseModel):
    """A recording file: responses keyed by model ID (`*` matches any model)."""

    model_config = ConfigDict(extra="forbid")

    description: str = ""
    responses: dict[str, list[FakeResponse]]


@dataclass(frozen=True, slots=True)
class RecordedCall:
    """What the fake was asked (for assertions)."""

    model: str
    system: str
    messages: tuple[ChatMessage, ...]
    schema_name: str
    max_tokens: int
    temperature: float


@dataclass
class FakeProvider:
    """`LLMProvider` that pops pre-recorded responses per model, in order."""

    responses: Mapping[str, Sequence[FakeResponse]]
    calls: list[RecordedCall] = field(default_factory=list)
    _queues: dict[str, deque[FakeResponse]] = field(init=False)

    def __post_init__(self) -> None:
        self._queues = defaultdict(deque)
        for model_id, items in self.responses.items():
            self._queues[model_id].extend(items)

    @classmethod
    def from_recording(cls, path: Path) -> "FakeProvider":
        """Load a `tests/recordings/*.json` file."""
        recording = Recording.model_validate_json(path.read_text(encoding="utf-8"))
        return cls(responses=recording.responses)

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
        """Return (or raise) the next recorded response for `model`."""
        self.calls.append(
            RecordedCall(
                model=model.id,
                system=system,
                messages=tuple(messages),
                schema_name=schema.name,
                max_tokens=max_tokens,
                temperature=temperature,
            )
        )
        queue = self._queues[model.id] or self._queues[ANY_MODEL]
        if not queue:
            raise UpstreamLLMError("No recorded response left.", retryable=False, model=model.id)
        response = queue.popleft()
        _raise_if_error(response, model.id)
        return StructuredResult(
            content=response.raw_content(),
            model=model.id,
            input_tokens=response.input_tokens,
            output_tokens=response.output_tokens,
            latency_ms=response.latency_ms,
            rate_limit=RateLimitSnapshot(),
        )


def _raise_if_error(response: FakeResponse, model_id: str) -> None:
    match response.error:
        case "rate_limited":
            raise ModelRateLimitedError(model_id, response.retry_after_s)
        case "unavailable":
            raise ModelUnavailableError(model_id, permanent=True)
        case "server_error":
            raise UpstreamLLMError("Recorded server error.", retryable=True, model=model_id)
        case "bad_request":
            raise UpstreamLLMError("Recorded bad request.", retryable=False, model=model_id)
        case None:
            return
