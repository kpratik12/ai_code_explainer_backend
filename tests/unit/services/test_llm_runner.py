import pytest

from app.core.errors import (
    ModelRateLimitedError,
    NoModelAvailableError,
    UpstreamLLMError,
)
from app.llm.adapters.fake import FakeProvider, FakeResponse
from app.llm.models import ModelRegistry
from app.llm.schemas import EXPLANATION_SCHEMA
from app.services.llm_runner import LLMRequest, LLMRunner, RetryPolicy
from tests.conftest import FakeClock
from tests.llm_helpers import MODEL_A, MODEL_B, make_registry

REQUEST = LLMRequest(
    system="s", messages=[], schema=EXPLANATION_SCHEMA, max_tokens=4000, temperature=0.1
)
OK = FakeResponse(content={"ok": True})
SERVER_ERROR = FakeResponse(error="server_error")
RATE_LIMITED = FakeResponse(error="rate_limited", retry_after_s=20)


class SleepRecorder:
    def __init__(self) -> None:
        self.delays: list[float] = []

    async def __call__(self, seconds: float) -> None:
        self.delays.append(seconds)


def _runner(
    provider: FakeProvider,
    registry: ModelRegistry,
    sleep: SleepRecorder,
    *,
    auto_fallback: bool = True,
) -> LLMRunner:
    return LLMRunner(
        provider,
        registry,
        RetryPolicy(max_retries=2, backoff_base_s=0.5),
        auto_fallback=auto_fallback,
        sleep=sleep,
        jitter=lambda: 0.0,
    )


async def test_success_uses_requested_model_and_caps_max_tokens(clock: FakeClock) -> None:
    registry = make_registry(clock)
    provider = FakeProvider(responses={MODEL_B: [OK]})

    outcome = await _runner(provider, registry, SleepRecorder()).call(
        registry.resolve(MODEL_B), REQUEST
    )

    assert (outcome.model.id, outcome.fallback_used, outcome.retries) == (MODEL_B, False, 0)
    assert provider.calls[0].max_tokens == 1000


async def test_retries_server_errors_twice_with_exponential_backoff(clock: FakeClock) -> None:
    registry = make_registry(clock)
    provider = FakeProvider(responses={MODEL_A: [SERVER_ERROR, SERVER_ERROR, OK]})
    sleep = SleepRecorder()

    outcome = await _runner(provider, registry, sleep).call(registry.resolve(MODEL_A), REQUEST)

    assert outcome.retries == 2
    assert sleep.delays == [0.5, 1.0]


async def test_gives_up_after_two_retries_without_fallback(clock: FakeClock) -> None:
    registry = make_registry(clock)
    provider = FakeProvider(responses={MODEL_A: [SERVER_ERROR] * 3, MODEL_B: [OK]})

    with pytest.raises(UpstreamLLMError):
        await _runner(provider, registry, SleepRecorder()).call(registry.resolve(MODEL_A), REQUEST)

    assert [call.model for call in provider.calls] == [MODEL_A] * 3


async def test_rate_limit_is_not_retried_and_falls_back_once(clock: FakeClock) -> None:
    registry = make_registry(clock)
    provider = FakeProvider(responses={MODEL_A: [RATE_LIMITED], MODEL_B: [OK]})
    sleep = SleepRecorder()

    outcome = await _runner(provider, registry, sleep).call(registry.resolve(MODEL_A), REQUEST)

    assert (outcome.model.id, outcome.requested_model, outcome.fallback_used) == (
        MODEL_B,
        MODEL_A,
        True,
    )
    assert sleep.delays == []
    assert registry.availability(MODEL_A).reason == "rate_limited"


async def test_unavailable_model_is_disabled_and_falls_back(clock: FakeClock) -> None:
    registry = make_registry(clock)
    provider = FakeProvider(responses={MODEL_A: [FakeResponse(error="unavailable")], MODEL_B: [OK]})

    outcome = await _runner(provider, registry, SleepRecorder()).call(
        registry.resolve(MODEL_A), REQUEST
    )

    assert outcome.fallback_used
    assert registry.availability(MODEL_A).reason == "disabled"


async def test_no_fallback_when_auto_fallback_is_off(clock: FakeClock) -> None:
    registry = make_registry(clock)
    provider = FakeProvider(responses={MODEL_A: [RATE_LIMITED], MODEL_B: [OK]})

    with pytest.raises(ModelRateLimitedError):
        await _runner(provider, registry, SleepRecorder(), auto_fallback=False).call(
            registry.resolve(MODEL_A), REQUEST
        )


async def test_fallback_happens_at_most_once(clock: FakeClock) -> None:
    registry = make_registry(clock)
    provider = FakeProvider(responses={MODEL_A: [RATE_LIMITED], MODEL_B: [RATE_LIMITED]})

    with pytest.raises(ModelRateLimitedError):
        await _runner(provider, registry, SleepRecorder()).call(registry.resolve(MODEL_A), REQUEST)

    assert [call.model for call in provider.calls] == [MODEL_A, MODEL_B]


async def test_unavailable_requested_model_goes_straight_to_fallback(clock: FakeClock) -> None:
    registry = make_registry(clock)
    registry.mark_rate_limited(MODEL_A, 60)
    provider = FakeProvider(responses={MODEL_B: [OK]})

    outcome = await _runner(provider, registry, SleepRecorder()).call(
        registry.resolve(MODEL_A), REQUEST
    )

    assert outcome.fallback_used
    assert [call.model for call in provider.calls] == [MODEL_B]


async def test_all_models_unavailable_raises(clock: FakeClock) -> None:
    registry = make_registry(clock)
    registry.mark_rate_limited(MODEL_A, 60)
    registry.mark_rate_limited(MODEL_B, 60)

    with pytest.raises(NoModelAvailableError):
        await _runner(FakeProvider(responses={}), registry, SleepRecorder()).call(
            registry.resolve(MODEL_A), REQUEST
        )


async def test_repeated_failures_open_the_circuit(clock: FakeClock) -> None:
    registry = make_registry(clock)
    provider = FakeProvider(responses={MODEL_A: [FakeResponse(error="bad_request")] * 5})
    runner = _runner(provider, registry, SleepRecorder(), auto_fallback=False)

    for _ in range(5):
        with pytest.raises(UpstreamLLMError):
            await runner.call(registry.resolve(MODEL_A), REQUEST)

    assert registry.availability(MODEL_A).reason == "circuit_open"
