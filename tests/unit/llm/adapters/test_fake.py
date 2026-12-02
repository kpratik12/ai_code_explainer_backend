from pathlib import Path

import pytest

from app.core.errors import ModelRateLimitedError, ModelUnavailableError, UpstreamLLMError
from app.llm.adapters.fake import FakeProvider, FakeResponse
from app.llm.provider import ModelSpec
from app.llm.schemas import EXPLANATION_SCHEMA

SPEC = ModelSpec(id="test/model-a", max_output_tokens=100)


async def _call(provider: FakeProvider, spec: ModelSpec = SPEC) -> str:
    result = await provider.complete_structured(
        system="s",
        messages=[],
        schema=EXPLANATION_SCHEMA,
        model=spec,
        max_tokens=10,
        temperature=0.1,
    )
    return result.content


async def test_fake_replays_per_model_then_wildcard_in_order() -> None:
    provider = FakeProvider(
        responses={
            SPEC.id: [FakeResponse(content={"n": 1})],
            "*": [FakeResponse(content="raw text")],
        }
    )

    first = await _call(provider)
    second = await _call(provider)

    assert first == '{"n": 1}'
    assert second == "raw text"
    assert [call.model for call in provider.calls] == [SPEC.id, SPEC.id]


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        ("rate_limited", ModelRateLimitedError),
        ("unavailable", ModelUnavailableError),
        ("server_error", UpstreamLLMError),
        ("bad_request", UpstreamLLMError),
    ],
)
async def test_fake_raises_recorded_errors(error: str, expected: type[Exception]) -> None:
    provider = FakeProvider(responses={"*": [FakeResponse.model_validate({"error": error})]})

    with pytest.raises(expected):
        await _call(provider)


async def test_fake_raises_when_recording_exhausted() -> None:
    with pytest.raises(UpstreamLLMError, match="No recorded response"):
        await _call(FakeProvider(responses={}))


async def test_fake_loads_recording_file(tmp_path: Path) -> None:
    path = tmp_path / "rec.json"
    path.write_text('{"responses": {"*": [{"content": {"ok": true}}]}}', encoding="utf-8")

    assert await _call(FakeProvider.from_recording(path)) == '{"ok": true}'
