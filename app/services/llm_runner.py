"""Calls the LLM with same-model retries, per-model circuit breaking and one fallback.

Rules (AGENTS.md §7.3):
- Same model: at most `max_retries` retries with exponential backoff + jitter, only on
  retryable errors (5xx, timeouts). A 429 is never retried on the same model.
- Fallback: on rate-limit or model-unavailable (or when the requested model is already
  unavailable), and only if auto-fallback is on, try the next available model once.
"""

import asyncio
import secrets
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass

import structlog

from app.core.errors import (
    ModelRateLimitedError,
    ModelUnavailableError,
    NoModelAvailableError,
    UpstreamLLMError,
)
from app.llm.models import ModelRegistry
from app.llm.provider import ChatMessage, JsonSchemaSpec, LLMProvider, ModelSpec, StructuredResult

log = structlog.get_logger(__name__)

Sleep = Callable[[float], Awaitable[None]]
Jitter = Callable[[], float]
_RANDOM = secrets.SystemRandom()


def _default_jitter() -> float:
    return _RANDOM.random()


@dataclass(frozen=True, slots=True)
class LLMRequest:
    """Everything needed for one structured completion, independent of the model."""

    system: str
    messages: Sequence[ChatMessage]
    schema: JsonSchemaSpec
    max_tokens: int
    temperature: float


@dataclass(frozen=True, slots=True)
class LLMCallOutcome:
    """A successful call and how it was obtained."""

    result: StructuredResult
    model: ModelSpec
    requested_model: str
    fallback_used: bool
    retries: int


@dataclass(frozen=True, slots=True)
class RetryPolicy:
    """Same-model retry settings."""

    max_retries: int
    backoff_base_s: float


class LLMRunner:
    """Executes `LLMRequest`s against the registry's models."""

    def __init__(
        self,
        provider: LLMProvider,
        registry: ModelRegistry,
        retry: RetryPolicy,
        *,
        auto_fallback: bool,
        sleep: Sleep = asyncio.sleep,
        jitter: Jitter = _default_jitter,
    ) -> None:
        self._provider = provider
        self._registry = registry
        self._retry = retry
        self._auto_fallback = auto_fallback
        self._sleep = sleep
        self._jitter = jitter

    async def call(
        self, requested: ModelSpec, request: LLMRequest, *, allow_fallback: bool = True
    ) -> LLMCallOutcome:
        """Call `requested` (or one fallback). Raises `UpstreamLLMError` on failure."""
        candidates = self._candidates(requested, allow_fallback)
        if not candidates:
            raise NoModelAvailableError("No model is available right now.")
        last_error: UpstreamLLMError | None = None
        for spec in candidates:
            try:
                result, retries = await self._call_with_retries(spec, request)
            except ModelRateLimitedError as exc:
                self._registry.mark_rate_limited(spec.id, exc.retry_after_s)
                last_error = exc
                continue
            except ModelUnavailableError as exc:
                self._registry.disable(spec.id)
                last_error = exc
                continue
            return LLMCallOutcome(
                result=result,
                model=spec,
                requested_model=requested.id,
                fallback_used=spec.id != requested.id,
                retries=retries,
            )
        raise last_error or NoModelAvailableError("No model is available right now.")

    def _candidates(self, requested: ModelSpec, allow_fallback: bool) -> list[ModelSpec]:
        candidates = [requested] if self._registry.is_available(requested.id) else []
        if allow_fallback and self._auto_fallback:
            fallback = self._registry.first_available_fallback(exclude=requested.id)
            if fallback is not None:
                candidates.append(fallback)
        return candidates

    async def _call_with_retries(
        self, spec: ModelSpec, request: LLMRequest
    ) -> tuple[StructuredResult, int]:
        attempt = 0
        while True:
            try:
                result = await self._provider.complete_structured(
                    system=request.system,
                    messages=request.messages,
                    schema=request.schema,
                    model=spec,
                    max_tokens=min(request.max_tokens, spec.max_output_tokens),
                    temperature=request.temperature,
                )
            except (ModelRateLimitedError, ModelUnavailableError):
                raise
            except UpstreamLLMError as exc:
                if exc.retryable and attempt < self._retry.max_retries:
                    await self._sleep(self._backoff_s(attempt))
                    attempt += 1
                    continue
                self._registry.record_failure(spec.id)
                log.warning(
                    "llm.call_failed", model=spec.id, retries=attempt, retryable=exc.retryable
                )
                raise
            self._registry.record_success(spec.id)
            self._registry.update_rate_limits(spec.id, result.rate_limit)
            return result, attempt

    def _backoff_s(self, attempt: int) -> float:
        base = self._retry.backoff_base_s * (1 << attempt)
        return base + self._jitter() * self._retry.backoff_base_s
