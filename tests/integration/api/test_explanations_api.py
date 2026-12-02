"""POST /api/v1/explanations end to end: real SQLite file, FakeProvider, no network."""

import pytest
from sqlalchemy.exc import OperationalError
from structlog.testing import capture_logs

from app.db.repositories.explanations import ExplanationRepository
from tests.api_helpers import CODE, api_client, api_settings, explain, recording

MODEL_A, MODEL_B, MODEL_C = "test/model-a", "test/model-b", "test/model-c"
OTHER_SESSION = "another-session-01"


async def test_explain_returns_grounded_explanation(database_url: str) -> None:
    async with api_client(api_settings(database_url), recording("explain_ok")) as client:
        response = await explain(client)

    body = response.json()
    assert response.status_code == 200
    assert body["status"] == "ok"
    assert body["id"].startswith("exp_")
    assert [s["segment_ids"] for s in body["sentences"]] == [["seg_1", "seg_2"], ["seg_3"]]
    assert [seg["id"] for seg in body["segments"]] == ["seg_1", "seg_2", "seg_3"]
    assert body["segments"][0] | {"start_line": 1, "end_line": 3} == body["segments"][0]
    assert body["meta"] == {
        "model": MODEL_A,
        "requested_model": MODEL_A,
        "fallback_used": False,
        "prompt_version": "explain.v1",
        "cached": False,
        "redactions": 0,
    }


async def test_explain_uses_requested_model(database_url: str) -> None:
    provider = recording("explain_ok")
    async with api_client(api_settings(database_url), provider) as client:
        response = await explain(client, model=MODEL_B)

    assert response.json()["meta"]["model"] == MODEL_B
    assert provider.calls[0].model == MODEL_B
    assert provider.calls[0].temperature <= 0.2


async def test_other_session_is_served_from_memory_cache(database_url: str) -> None:
    provider = recording("explain_ok")
    async with api_client(api_settings(database_url), provider) as client:
        first = await explain(client)
        second = await explain(client, code=CODE + "\n\n", session=OTHER_SESSION)

    assert first.json()["meta"]["cached"] is False
    assert second.json()["meta"]["cached"] is True
    assert second.json()["id"] != first.json()["id"]
    assert len(provider.calls) == 1


async def test_sqlite_cache_hit_after_restart_skips_llm(database_url: str) -> None:
    settings = api_settings(database_url)
    async with api_client(settings, recording("explain_ok")) as client:
        await explain(client)
    provider = recording("explain_ok")
    async with api_client(settings, provider) as client:
        response = await explain(client, session=OTHER_SESSION)

    assert response.json()["meta"]["cached"] is True
    assert response.json()["sentences"]
    assert provider.calls == []


async def test_cache_is_per_model(database_url: str) -> None:
    provider = recording("explain_ok")
    async with api_client(api_settings(database_url), provider) as client:
        await explain(client)
        response = await explain(client, model=MODEL_B)

    assert response.json()["meta"]["cached"] is False
    assert len(provider.calls) == 2


async def test_cache_lookup_failure_is_logged_and_request_continues(
    database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def broken_lookup(*_: object) -> None:
        raise OperationalError("SELECT", {}, Exception("disk I/O error"))

    monkeypatch.setattr(ExplanationRepository, "get_by_cache_key", broken_lookup)
    provider = recording("explain_ok")
    async with api_client(api_settings(database_url), provider) as client:
        with capture_logs() as logs:
            response = await explain(client)

    assert response.status_code == 200
    assert response.json()["status"] == "ok"
    assert any(entry["event"] == "cache.lookup_failed" for entry in logs)


async def test_invalid_answer_is_repaired_with_one_extra_call(database_url: str) -> None:
    provider = recording("explain_repaired")
    async with api_client(api_settings(database_url), provider) as client:
        response = await explain(client)

    repair_feedback = provider.calls[1].messages[-1].content
    assert response.json()["status"] == "ok"
    assert len(provider.calls) == 2
    assert "seg_42" in repair_feedback
    assert "line number" in repair_feedback


async def test_invalid_repair_returns_low_confidence_without_invalid_anchors(
    database_url: str,
) -> None:
    provider = recording("explain_invalid_twice")
    async with api_client(api_settings(database_url), provider) as client:
        response = await explain(client)

    body = response.json()
    assert body["status"] == "low_confidence"
    assert body["confidence"] == "low"
    assert body["sentences"][0]["segment_ids"] == ["seg_1"]
    assert "numpy" not in body["sentences"][0]["identifiers"]
    assert len(provider.calls) == 2


async def test_unparseable_output_degrades_to_ast_only(database_url: str) -> None:
    async with api_client(api_settings(database_url), recording("explain_unparseable")) as client:
        response = await explain(client)

    body = response.json()
    assert response.status_code == 200
    assert (body["status"], body["degraded_reason"]) == ("degraded", "invalid_output")
    assert body["sentences"] == []
    assert body["meta"]["model"] is None
    assert body["segments"]


async def test_rate_limited_model_falls_back_and_reports_it(database_url: str) -> None:
    provider = recording("explain_rate_limited_fallback")
    async with api_client(api_settings(database_url), provider) as client:
        response = await explain(client)
        models = (await client.get("/api/v1/models")).json()["models"]

    meta = response.json()["meta"]
    assert (meta["model"], meta["requested_model"], meta["fallback_used"]) == (
        MODEL_B,
        MODEL_A,
        True,
    )
    model_a = next(m for m in models if m["id"] == MODEL_A)
    assert model_a["available"] is False
    assert model_a["available_after"] is not None


async def test_upstream_errors_degrade_instead_of_failing(database_url: str) -> None:
    async with api_client(api_settings(database_url), recording("explain_server_errors")) as c:
        response = await explain(c)

    assert response.status_code == 200
    assert response.json()["degraded_reason"] == "llm_error"


async def test_missing_api_key_serves_degraded_results(database_url: str) -> None:
    async with api_client(api_settings(database_url), None) as client:
        response = await explain(client)

    assert response.status_code == 200
    assert response.json()["degraded_reason"] == "llm_not_configured"


async def test_all_models_unavailable_degrades(database_url: str) -> None:
    provider = recording("explain_rate_limited_fallback")
    settings = api_settings(database_url, llm_auto_fallback=False)
    async with api_client(settings, provider) as client:
        first = await explain(client)
        second = await explain(client, code="x = 1\n")

    assert first.json()["degraded_reason"] == "llm_unavailable"
    assert second.json()["degraded_reason"] == "llm_unavailable"
    assert len(provider.calls) == 1


@pytest.mark.parametrize("model", [MODEL_C, "test/unknown"])
async def test_disabled_or_unknown_model_is_rejected(database_url: str, model: str) -> None:
    provider = recording("explain_ok")
    async with api_client(api_settings(database_url), provider) as client:
        response = await explain(client, model=model)

    assert response.status_code == 422
    assert provider.calls == []


async def test_syntax_errors_return_422_with_locations(database_url: str) -> None:
    async with api_client(api_settings(database_url), recording("explain_ok")) as client:
        response = await explain(client, code="def broken(:\n")

    body = response.json()
    assert response.status_code == 422
    assert body["type"] == "/problems/code-syntax-error"
    assert body["errors"][0]["line"] == 1


async def test_code_over_line_limit_returns_413(database_url: str) -> None:
    settings = api_settings(database_url, max_code_lines=2)
    async with api_client(settings, recording("explain_ok")) as client:
        response = await explain(client)

    assert response.status_code == 413
    assert response.json()["unit"] == "lines"


async def test_oversized_body_returns_413(database_url: str) -> None:
    settings = api_settings(database_url, max_request_bytes=100)
    async with api_client(settings, recording("explain_ok")) as client:
        response = await explain(client, code="x = 1\n" * 50)

    assert response.status_code == 413


async def test_undetectable_language_returns_400(database_url: str) -> None:
    async with api_client(api_settings(database_url), recording("explain_ok")) as client:
        response = await client.post("/api/v1/explanations", json={"code": "x"})

    assert response.status_code == 400
    assert response.json()["type"] == "/problems/language-undetected"


@pytest.mark.parametrize(
    "payload",
    [{"code": ""}, {"code": "x = 1", "extra": True}, {"code": "x = 1", "language": "ruby"}],
)
async def test_invalid_payloads_return_422(database_url: str, payload: dict[str, object]) -> None:
    async with api_client(api_settings(database_url), recording("explain_ok")) as client:
        response = await client.post("/api/v1/explanations", json=payload)

    assert response.status_code == 422


async def test_invalid_session_header_returns_422(database_url: str) -> None:
    async with api_client(api_settings(database_url), recording("explain_ok")) as client:
        response = await client.post(
            "/api/v1/explanations", json={"code": CODE}, headers={"X-Session-Id": "bad id!"}
        )

    assert response.status_code == 422


async def test_secrets_are_redacted_before_llm_storage_and_response(database_url: str) -> None:
    secret = "gsk" + "_" + "Q" * 24
    code = f'API_KEY = "{secret}"\n' + CODE
    provider = recording("explain_ok")
    async with api_client(api_settings(database_url), provider) as client:
        response = await explain(client, code=code)
        stored = await client.get(f"/api/v1/explanations/{response.json()['id']}")

    assert secret not in response.text
    assert secret not in stored.text
    assert secret not in provider.calls[0].messages[0].content
    assert response.json()["meta"]["redactions"] == 1
    assert len(response.json()["code"]) == len(code)


async def test_leading_blank_lines_keep_line_numbers(database_url: str) -> None:
    async with api_client(api_settings(database_url), None) as client:
        response = await explain(client, code="\n\n" + CODE)

    assert response.json()["segments"][0]["start_line"] == 3


async def test_logs_never_contain_code_or_prompts(database_url: str) -> None:
    marker = "very_distinctive_identifier_xyz"
    code = f"def {marker}():\n    return 1\n"
    async with api_client(api_settings(database_url), recording("explain_repaired")) as client:
        with capture_logs() as logs:
            await explain(client, code=code)

    events = {entry["event"] for entry in logs}
    assert {"llm.call", "explanation.completed"} <= events
    assert marker not in str(logs)
    llm_call = next(entry for entry in logs if entry["event"] == "llm.call")
    assert {"model", "requested_model", "prompt_version", "validation_result"} <= set(llm_call)
