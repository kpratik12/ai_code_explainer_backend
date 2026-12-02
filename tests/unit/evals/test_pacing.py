from collections.abc import Sequence

import pytest

from app.core.errors import ModelRateLimitedError, UpstreamLLMError
from app.llm.adapters.fake import FakeProvider, FakeResponse
from app.llm.prompt_builder import Prompt
from app.llm.provider import (
    ChatMessage,
    JsonSchemaSpec,
    ModelSpec,
    RateLimitSnapshot,
    StructuredResult,
)
from evals.pacing import EvalAbortedError, PacedCaller, PacingPolicy, wait_after

MODEL = ModelSpec(id="test/model", max_output_tokens=500)
PROMPT = Prompt(version="explain.v1", system="s", messages=(ChatMessage(role="user", content="u"),))
POLICY = PacingPolicy(
    max_retries=2, backoff_base_s=0.5, default_retry_after_s=10.0, max_wait_s=60.0
)
OK = FakeResponse(content={"sentences": [], "confidence": "high", "assumptions": []})


class SleepRecorder:
    def __init__(self) -> None:
        self.waits: list[float] = []

    async def __call__(self, seconds: float) -> None:
        self.waits.append(seconds)


class SnapshotProvider:
    """Returns results carrying the given rate-limit snapshots, in order."""

    def __init__(self, snapshots: Sequence[RateLimitSnapshot]) -> None:
        self._snapshots = list(snapshots)
        self.calls = 0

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
        snapshot = self._snapshots[self.calls]
        self.calls += 1
        return _result(snapshot)


def _result(snapshot: RateLimitSnapshot, tokens: tuple[int, int] = (100, 50)) -> StructuredResult:
    return StructuredResult(
        content="{}",
        model=MODEL.id,
        input_tokens=tokens[0],
        output_tokens=tokens[1],
        latency_ms=1,
        rate_limit=snapshot,
    )


async def _complete(caller: PacedCaller) -> StructuredResult:
    return await caller.complete(PROMPT, MODEL, max_tokens=500, temperature=0.1)


@pytest.mark.parametrize(
    ("snapshot", "expected"),
    [
        (RateLimitSnapshot(remaining_requests=5, remaining_tokens=10_000), 0.0),
        (RateLimitSnapshot(retry_after_s=4.0), 4.0),
        (RateLimitSnapshot(remaining_requests=0, reset_requests_s=2.5), 2.5),
        (RateLimitSnapshot(remaining_tokens=120, reset_tokens_s=7.0), 7.0),
        (RateLimitSnapshot(remaining_requests=0), None),
    ],
)
def test_wait_after_reads_rate_limit_headers(
    snapshot: RateLimitSnapshot, expected: float | None
) -> None:
    assert wait_after(_result(snapshot)) == expected


async def test_waits_for_retry_after_on_429_then_retries_the_same_model() -> None:
    provider = FakeProvider(
        responses={"*": [FakeResponse(error="rate_limited", retry_after_s=7.0), OK]}
    )
    sleep = SleepRecorder()

    await _complete(PacedCaller(provider, POLICY, sleep))

    assert sleep.waits == [7.0]
    assert [call.model for call in provider.calls] == [MODEL.id, MODEL.id]


async def test_uses_the_default_wait_when_429_has_no_retry_after() -> None:
    provider = FakeProvider(responses={"*": [FakeResponse(error="rate_limited"), OK]})
    sleep = SleepRecorder()

    await _complete(PacedCaller(provider, POLICY, sleep))

    assert sleep.waits == [POLICY.default_retry_after_s]


async def test_gives_up_after_too_many_rate_limits() -> None:
    limited = FakeResponse(error="rate_limited", retry_after_s=1.0)
    provider = FakeProvider(responses={"*": [limited] * (POLICY.max_rate_limit_waits + 1)})

    with pytest.raises(ModelRateLimitedError):
        await _complete(PacedCaller(provider, POLICY, SleepRecorder()))


async def test_retries_server_errors_with_exponential_backoff() -> None:
    error = FakeResponse(error="server_error")
    provider = FakeProvider(responses={"*": [error, error, OK]})
    sleep = SleepRecorder()

    await _complete(PacedCaller(provider, POLICY, sleep))

    assert sleep.waits == [0.5, 1.0]


async def test_does_not_retry_a_bad_request() -> None:
    provider = FakeProvider(responses={"*": [FakeResponse(error="bad_request"), OK]})

    with pytest.raises(UpstreamLLMError):
        await _complete(PacedCaller(provider, POLICY, SleepRecorder()))
    assert len(provider.calls) == 1


async def test_waits_for_the_token_window_before_the_next_call() -> None:
    low_tokens = RateLimitSnapshot(remaining_tokens=10, reset_tokens_s=3.0)
    provider = SnapshotProvider([low_tokens, RateLimitSnapshot()])
    sleep = SleepRecorder()
    caller = PacedCaller(provider, POLICY, sleep)

    await _complete(caller)
    assert sleep.waits == []
    await _complete(caller)

    assert sleep.waits == [3.0]


async def test_aborts_when_the_window_resets_too_far_away() -> None:
    far = RateLimitSnapshot(remaining_requests=0, reset_requests_s=POLICY.max_wait_s + 1)
    caller = PacedCaller(SnapshotProvider([far, RateLimitSnapshot()]), POLICY, SleepRecorder())
    await _complete(caller)

    with pytest.raises(EvalAbortedError):
        await _complete(caller)
