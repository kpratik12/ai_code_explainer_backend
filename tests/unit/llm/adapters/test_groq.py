"""GroqProvider against respx-mocked HTTP. Never touches the real Groq API."""

import json
from collections.abc import AsyncIterator

import httpx
import pytest
import respx
from pydantic import SecretStr

from app.core.errors import ModelRateLimitedError, ModelUnavailableError, UpstreamLLMError
from app.llm.adapters.groq import (
    GroqProvider,
    create_groq_client,
    parse_duration_s,
    rate_limit_snapshot,
)
from app.llm.provider import ChatMessage, ModelSpec
from app.llm.schemas import EXPLANATION_SCHEMA

COMPLETIONS_URL = "https://api.groq.com/openai/v1/chat/completions"
SPEC = ModelSpec(id="test/model-a", max_output_tokens=2000)
CONTENT = {"sentences": [], "confidence": "high", "assumptions": []}


def _completion(content: str) -> dict[str, object]:
    return {
        "id": "chatcmpl-test",
        "object": "chat.completion",
        "created": 0,
        "model": SPEC.id,
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": content},
                "finish_reason": "stop",
            }
        ],
        "usage": {"prompt_tokens": 42, "completion_tokens": 7, "total_tokens": 49},
    }


def _error(code: str, message: str = "error") -> dict[str, object]:
    return {"error": {"message": message, "type": "invalid_request_error", "code": code}}


@pytest.fixture
async def mocked() -> AsyncIterator[respx.MockRouter]:
    with respx.mock(assert_all_called=True) as router:
        yield router


async def _call(provider: GroqProvider | None = None) -> object:
    groq_provider = provider or GroqProvider(create_groq_client(SecretStr("test-key"), 5.0))
    return await groq_provider.complete_structured(
        system="system prompt",
        messages=[
            ChatMessage(role="user", content="u"),
            ChatMessage(role="assistant", content="a"),
        ],
        schema=EXPLANATION_SCHEMA,
        model=SPEC,
        max_tokens=500,
        temperature=0.1,
    )


async def test_success_returns_content_usage_and_rate_limits(mocked: respx.MockRouter) -> None:
    route = mocked.post(COMPLETIONS_URL).mock(
        return_value=httpx.Response(
            200,
            json=_completion(json.dumps(CONTENT)),
            headers={
                "x-ratelimit-remaining-requests": "99",
                "x-ratelimit-remaining-tokens": "0",
                "x-ratelimit-reset-tokens": "7.5s",
            },
        )
    )

    result = await _call()

    sent = json.loads(route.calls.last.request.content)
    assert sent["response_format"]["type"] == "json_schema"
    assert sent["response_format"]["json_schema"]["strict"] is True
    assert sent["max_completion_tokens"] == 500
    assert sent["stream"] is False
    assert "tools" not in sent
    assert [m["role"] for m in sent["messages"]] == ["system", "user", "assistant"]
    assert result.content == json.dumps(CONTENT)
    assert (result.input_tokens, result.output_tokens) == (42, 7)
    assert result.rate_limit.remaining_tokens == 0
    assert result.rate_limit.reset_tokens_s == 7.5


async def test_429_raises_rate_limited_with_retry_after(mocked: respx.MockRouter) -> None:
    mocked.post(COMPLETIONS_URL).mock(
        return_value=httpx.Response(
            429, json=_error("rate_limit_exceeded"), headers={"retry-after": "17"}
        )
    )

    with pytest.raises(ModelRateLimitedError) as caught:
        await _call()

    assert caught.value.retry_after_s == 17.0


async def test_500_raises_retryable_upstream_error(mocked: respx.MockRouter) -> None:
    mocked.post(COMPLETIONS_URL).mock(return_value=httpx.Response(500, json=_error("server")))

    with pytest.raises(UpstreamLLMError) as caught:
        await _call()

    assert caught.value.retryable


async def test_timeout_raises_retryable_upstream_error(mocked: respx.MockRouter) -> None:
    mocked.post(COMPLETIONS_URL).mock(side_effect=httpx.ReadTimeout("timed out"))

    with pytest.raises(UpstreamLLMError) as caught:
        await _call()

    assert caught.value.retryable


@pytest.mark.parametrize(
    ("status", "code"), [(404, "model_not_found"), (400, "model_decommissioned")]
)
async def test_missing_model_raises_unavailable(
    mocked: respx.MockRouter, status: int, code: str
) -> None:
    mocked.post(COMPLETIONS_URL).mock(return_value=httpx.Response(status, json=_error(code)))

    with pytest.raises(ModelUnavailableError):
        await _call()


@pytest.mark.parametrize("status", [400, 401])
async def test_client_errors_are_not_retryable(mocked: respx.MockRouter, status: int) -> None:
    mocked.post(COMPLETIONS_URL).mock(return_value=httpx.Response(status, json=_error("bad")))

    with pytest.raises(UpstreamLLMError) as caught:
        await _call()

    assert not caught.value.retryable
    assert "test-key" not in str(caught.value)


async def test_malformed_json_content_is_returned_for_validation(
    mocked: respx.MockRouter,
) -> None:
    mocked.post(COMPLETIONS_URL).mock(
        return_value=httpx.Response(200, json=_completion("{not json"))
    )

    result = await _call()

    assert result.content == "{not json"


async def test_schema_validation_failure_becomes_empty_content(
    mocked: respx.MockRouter,
) -> None:
    mocked.post(COMPLETIONS_URL).mock(
        return_value=httpx.Response(400, json=_error("json_validate_failed"))
    )

    result = await _call()

    assert result.content == ""


async def test_unexpected_errors_are_wrapped(mocked: respx.MockRouter) -> None:
    mocked.post(COMPLETIONS_URL).mock(return_value=httpx.Response(200, content=b"\x00not-json"))

    with pytest.raises(UpstreamLLMError) as caught:
        await _call()

    assert not caught.value.retryable


@pytest.mark.parametrize(
    ("value", "seconds"),
    [("2m59.5s", 179.5), ("7.66s", 7.66), ("120ms", 0.12), ("1h", 3600.0), ("", None), ("x", None)],
)
def test_parse_duration(value: str, seconds: float | None) -> None:
    parsed = parse_duration_s(value)

    assert parsed == pytest.approx(seconds) if seconds is not None else parsed is None


def test_rate_limit_snapshot_tolerates_malformed_headers() -> None:
    snapshot = rate_limit_snapshot({"x-ratelimit-remaining-requests": "abc", "retry-after": "?"})

    assert snapshot.remaining_requests is None
    assert snapshot.retry_after_s is None
