"""POST /api/v1/explanations/{id}/optimize end to end: real SQLite file, FakeProvider."""

import httpx
from structlog.testing import capture_logs

from app.core.config import Settings
from app.llm.adapters.fake import ANY_MODEL, FakeProvider, FakeResponse
from tests.api_helpers import CODE, api_client, api_settings, explain, recording

MODEL_A, MODEL_B = "test/model-a", "test/model-b"
OPTIMIZED = "def total(values):\n    return sum(values)\n"


def optimize_settings(database_url: str, **overrides: object) -> Settings:
    """API settings with the optimize feature on."""
    return api_settings(database_url, feature_optimize_diff=True, **overrides)


async def optimize(
    client: httpx.AsyncClient, explanation_id: str, **fields: object
) -> httpx.Response:
    """POST /api/v1/explanations/{id}/optimize."""
    return await client.post(f"/api/v1/explanations/{explanation_id}/optimize", json=fields)


async def _explained_id(client: httpx.AsyncClient) -> str:
    response = await explain(client)
    explanation_id = response.json()["id"]
    assert isinstance(explanation_id, str)
    return explanation_id


async def test_optimize_returns_validated_suggestion(database_url: str) -> None:
    provider = recording("optimize_ok")
    async with api_client(optimize_settings(database_url), provider) as client:
        explanation_id = await _explained_id(client)
        response = await optimize(client, explanation_id)

    body = response.json()
    assert response.status_code == 200
    assert (body["status"], body["degraded_reason"]) == ("ok", None)
    assert body["explanation_id"] == explanation_id
    assert body["original_code"] == CODE
    assert body["optimized_code"] == OPTIMIZED
    assert body["changes"]
    assert body["confidence"] == "high"
    assert body["meta"] == {
        "model": MODEL_A,
        "requested_model": MODEL_A,
        "fallback_used": False,
        "prompt_version": "optimize.v1",
        "cached": False,
        "redactions": 0,
    }
    assert provider.calls[1].schema_name == "code_optimization"
    assert provider.calls[1].temperature <= 0.2


async def test_optimize_is_not_found_while_the_flag_is_off(database_url: str) -> None:
    provider = recording("optimize_ok")
    async with api_client(api_settings(database_url), provider) as client:
        explanation_id = await _explained_id(client)
        response = await optimize(client, explanation_id)

    assert response.status_code == 404
    assert response.headers["content-type"].startswith("application/problem+json")
    assert len(provider.calls) == 1


async def test_optimize_unknown_explanation_is_not_found(database_url: str) -> None:
    async with api_client(optimize_settings(database_url), recording("optimize_ok")) as client:
        response = await optimize(client, "exp_missing")

    assert response.status_code == 404


async def test_optimize_rejects_a_model_outside_the_registry(database_url: str) -> None:
    provider = recording("optimize_ok")
    async with api_client(optimize_settings(database_url), provider) as client:
        explanation_id = await _explained_id(client)
        response = await optimize(client, explanation_id, model="not/a-model")

    assert response.status_code == 422
    assert len(provider.calls) == 1


async def test_optimize_rejects_unknown_body_fields(database_url: str) -> None:
    async with api_client(optimize_settings(database_url), recording("optimize_ok")) as client:
        explanation_id = await _explained_id(client)
        response = await optimize(client, explanation_id, code="print(1)")

    assert response.status_code == 422


async def test_repeat_optimize_is_served_from_cache(database_url: str) -> None:
    provider = recording("optimize_ok")
    async with api_client(optimize_settings(database_url), provider) as client:
        explanation_id = await _explained_id(client)
        await optimize(client, explanation_id)
        second = await optimize(client, explanation_id)

    assert second.json()["meta"]["cached"] is True
    assert second.json()["optimized_code"] == OPTIMIZED
    assert len(provider.calls) == 2


async def test_invalid_suggestion_is_repaired_with_one_extra_call(database_url: str) -> None:
    provider = recording("optimize_repaired")
    async with api_client(optimize_settings(database_url), provider) as client:
        explanation_id = await _explained_id(client)
        response = await optimize(client, explanation_id)

    assert response.json()["status"] == "ok"
    assert len(provider.calls) == 3
    assert "syntax errors" in provider.calls[2].messages[-1].content


async def test_invalid_repair_degrades_without_showing_code(database_url: str) -> None:
    provider = recording("optimize_invalid_twice")
    async with api_client(optimize_settings(database_url), provider) as client:
        explanation_id = await _explained_id(client)
        response = await optimize(client, explanation_id)

    body = response.json()
    assert response.status_code == 200
    assert (body["status"], body["degraded_reason"]) == ("degraded", "invalid_output")
    assert body["optimized_code"] is None
    assert body["changes"] == []
    assert body["meta"]["model"] is None


async def test_rate_limited_model_falls_back_and_reports_it(database_url: str) -> None:
    provider = recording("optimize_rate_limited_fallback")
    async with api_client(optimize_settings(database_url), provider) as client:
        explanation_id = await _explained_id(client)
        response = await optimize(client, explanation_id)

    meta = response.json()["meta"]
    assert response.json()["status"] == "ok"
    assert (meta["model"], meta["requested_model"], meta["fallback_used"]) == (
        MODEL_B,
        MODEL_A,
        True,
    )


async def test_optimize_without_an_llm_degrades(database_url: str) -> None:
    async with api_client(optimize_settings(database_url), None) as client:
        explanation_id = await _explained_id(client)
        response = await optimize(client, explanation_id)

    body = response.json()
    assert response.status_code == 200
    assert (body["status"], body["degraded_reason"]) == ("degraded", "llm_not_configured")


async def test_optimize_logs_never_contain_code(database_url: str) -> None:
    async with api_client(optimize_settings(database_url), recording("optimize_ok")) as client:
        explanation_id = await _explained_id(client)
        with capture_logs() as logs:
            await optimize(client, explanation_id)

    logged = str(logs)
    assert any(entry["event"] == "optimization.completed" for entry in logs)
    assert "sum(values)" not in logged
    assert "return" not in logged


def _provider(
    *optimize_answers: FakeResponse, fallback: list[FakeResponse] | None = None
) -> FakeProvider:
    """Explain answer from explain_ok, then the given optimize answers on the default model."""
    explain_answer = recording("explain_ok").responses[ANY_MODEL][0]
    return FakeProvider(
        responses={MODEL_A: [explain_answer, *optimize_answers], MODEL_B: fallback or []}
    )


async def test_every_model_rate_limited_degrades_as_unavailable(database_url: str) -> None:
    limited = FakeResponse(error="rate_limited", retry_after_s=30)
    provider = _provider(limited, fallback=[limited])
    async with api_client(optimize_settings(database_url), provider) as client:
        explanation_id = await _explained_id(client)
        response = await optimize(client, explanation_id)

    assert response.json()["degraded_reason"] == "llm_unavailable"


async def test_provider_error_degrades_as_llm_error(database_url: str) -> None:
    provider = _provider(FakeResponse(error="bad_request"))
    async with api_client(optimize_settings(database_url), provider) as client:
        explanation_id = await _explained_id(client)
        response = await optimize(client, explanation_id)

    assert response.json()["degraded_reason"] == "llm_error"


async def test_failed_repair_call_degrades_as_invalid_output(database_url: str) -> None:
    broken = recording("optimize_repaired").responses[ANY_MODEL][1]
    provider = _provider(broken, FakeResponse(error="bad_request"))
    async with api_client(optimize_settings(database_url), provider) as client:
        explanation_id = await _explained_id(client)
        response = await optimize(client, explanation_id)

    assert response.json()["degraded_reason"] == "invalid_output"
    assert len(provider.calls) == 3
