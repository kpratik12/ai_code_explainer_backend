"""Rate-limit-aware calls for eval runs: one model, one request at a time, no fallback.

Unlike `services.llm_runner`, an eval must stay on the model it scores, so it waits instead
of falling back: for `retry-after` on a 429, and for the reset time when Groq's
`x-ratelimit-remaining-*` headers say the next request would not fit.
"""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass

import structlog

from app.core.errors import ModelRateLimitedError, ModelUnavailableError, UpstreamLLMError
from app.llm.prompt_builder import Prompt
from app.llm.provider import LLMProvider, ModelSpec, RateLimitSnapshot, StructuredResult
from app.llm.schemas import EXPLANATION_SCHEMA

log = structlog.get_logger(__name__)

Sleep = Callable[[float], Awaitable[None]]

DEFAULT_RETRY_AFTER_S = 10.0
MAX_RATE_LIMIT_WAITS = 5
MAX_WAIT_S = 300.0


class EvalAbortedError(Exception):
    """The run cannot continue (e.g. the next rate-limit window is too far away)."""


@dataclass(frozen=True, slots=True)
class PacingPolicy:
    """How long and how often to wait or retry."""

    max_retries: int
    backoff_base_s: float
    default_retry_after_s: float = DEFAULT_RETRY_AFTER_S
    max_rate_limit_waits: int = MAX_RATE_LIMIT_WAITS
    max_wait_s: float = MAX_WAIT_S


def wait_after(result: StructuredResult) -> float | None:
    """Seconds to wait before the next call, from the rate-limit headers of `result`.

    The next call is assumed to need about as many tokens as this one. Returns None when a
    wait is needed but the headers give no reset time.
    """
    limits: RateLimitSnapshot = result.rate_limit
    if limits.retry_after_s:
        return limits.retry_after_s
    if limits.remaining_requests == 0:
        return limits.reset_requests_s
    needed = result.input_tokens + result.output_tokens
    if limits.remaining_tokens is not None and limits.remaining_tokens < needed:
        return limits.reset_tokens_s
    return 0.0


class PacedCaller:
    """Calls one provider sequentially, honouring rate limits and retrying transient errors."""

    def __init__(self, provider: LLMProvider, policy: PacingPolicy, sleep: Sleep) -> None:
        self._provider = provider
        self._policy = policy
        self._sleep = sleep
        self._pending_wait_s = 0.0

    async def complete(
        self, prompt: Prompt, model: ModelSpec, *, max_tokens: int, temperature: float
    ) -> StructuredResult:
        """One structured completion. Raises `UpstreamLLMError` or `EvalAbortedError`."""
        rate_limit_waits = 0
        retries = 0
        while True:
            await self._wait()
            try:
                result = await self._provider.complete_structured(
                    system=prompt.system,
                    messages=prompt.messages,
                    schema=EXPLANATION_SCHEMA,
                    model=model,
                    max_tokens=max_tokens,
                    temperature=temperature,
                )
            except ModelRateLimitedError as exc:
                rate_limit_waits += 1
                if rate_limit_waits > self._policy.max_rate_limit_waits:
                    raise
                self._pending_wait_s = exc.retry_after_s or self._policy.default_retry_after_s
                log.info("eval.rate_limited", model=model.id, retry_after_s=self._pending_wait_s)
                continue
            except ModelUnavailableError:
                raise
            except UpstreamLLMError as exc:
                if not exc.retryable or retries >= self._policy.max_retries:
                    raise
                self._pending_wait_s = self._policy.backoff_base_s * 2**retries
                retries += 1
                continue
            wait = wait_after(result)
            self._pending_wait_s = self._policy.default_retry_after_s if wait is None else wait
            return result

    async def _wait(self) -> None:
        wait_s, self._pending_wait_s = self._pending_wait_s, 0.0
        if wait_s <= 0:
            return
        if wait_s > self._policy.max_wait_s:
            raise EvalAbortedError(
                f"Rate-limit window resets in {wait_s:.0f}s "
                f"(more than {self._policy.max_wait_s:.0f}s)."
            )
        log.info("eval.waiting", seconds=round(wait_s, 2))
        await self._sleep(wait_s)
