"""History, single result, feedback, models, analyze, readiness and rate limits."""

from sqlalchemy import text

from app.db.session import Database
from tests.api_helpers import SESSION, api_client, api_settings, explain, recording
from tests.conftest import FakeClock

HISTORY_URL = "/api/v1/explanations"


async def test_get_single_result_round_trips(database_url: str) -> None:
    async with api_client(api_settings(database_url), recording("explain_ok")) as client:
        created = (await explain(client)).json()
        fetched = await client.get(f"/api/v1/explanations/{created['id']}")
        missing = await client.get("/api/v1/explanations/exp_missing")

    assert fetched.status_code == 200
    assert fetched.json() == created
    assert missing.status_code == 404


async def test_history_is_hidden_while_flag_is_off(database_url: str) -> None:
    async with api_client(api_settings(database_url), None) as client:
        response = await client.get(HISTORY_URL, headers={"X-Session-Id": SESSION})

    assert response.status_code == 404


async def test_history_lists_session_items_newest_first_with_cursor(database_url: str) -> None:
    settings = api_settings(database_url, feature_history=True)
    clock = FakeClock()
    async with api_client(settings, None, clock) as client:
        ids = []
        for i in range(3):
            clock.advance(1)
            ids.append((await explain(client, code=f"x{i} = {i}\n")).json()["id"])
        await client.post(
            "/api/v1/explanations",
            json={"code": "y = 1", "language": "python"},
            headers={"X-Session-Id": "another-session"},
        )
        first = (await client.get(HISTORY_URL, params={"limit": 2}, headers=_session())).json()
        second = (
            await client.get(
                HISTORY_URL,
                params={"limit": 2, "cursor": first["next_cursor"]},
                headers=_session(),
            )
        ).json()

    assert [item["id"] for item in first["items"]] == ids[::-1][:2]
    assert [item["id"] for item in second["items"]] == ids[:1]
    assert second["next_cursor"] is None
    assert first["items"][0]["preview"] == "x2 = 2"
    assert first["items"][0]["status"] == "degraded"


async def test_history_requires_session_header_and_valid_cursor(database_url: str) -> None:
    settings = api_settings(database_url, feature_history=True)
    async with api_client(settings, None) as client:
        no_session = await client.get(HISTORY_URL)
        bad_cursor = await client.get(HISTORY_URL, params={"cursor": "%%%"}, headers=_session())

    assert no_session.status_code == 422
    assert bad_cursor.status_code == 422


async def test_feedback_is_hidden_while_flag_is_off(database_url: str) -> None:
    async with api_client(api_settings(database_url), None) as client:
        created = (await explain(client)).json()
        response = await client.post(_feedback_url(created["id"]), json={"rating": "up"})

    assert response.status_code == 404


async def test_feedback_is_stored_with_redacted_comment(database_url: str) -> None:
    settings = api_settings(database_url, feature_feedback=True)
    secret = "AKIA" + "Z" * 16
    async with api_client(settings, None) as client:
        created = (await explain(client)).json()
        response = await client.post(
            _feedback_url(created["id"]),
            json={"rating": "down", "comment": f"leaked {secret}"},
            headers=_session(),
        )
        missing = await client.post(_feedback_url("exp_missing"), json={"rating": "up"})

    database = Database(database_url)
    async with database.read_session() as session:
        comment = (await session.execute(text("SELECT comment FROM feedback"))).scalar_one()
    await database.dispose()
    assert response.status_code == 201
    assert response.json()["rating"] == "down"
    assert secret not in comment
    assert missing.status_code == 404


async def test_models_lists_enabled_models_with_default(database_url: str) -> None:
    async with api_client(api_settings(database_url), None) as client:
        response = await client.get("/api/v1/models")

    models = response.json()["models"]
    assert [m["id"] for m in models] == ["test/model-a", "test/model-b"]
    assert [m["is_default"] for m in models] == [True, False]
    assert all(m["available"] and m["available_after"] is None for m in models)


async def test_analyze_returns_segments_without_calling_llm(database_url: str) -> None:
    provider = recording("explain_ok")
    async with api_client(api_settings(database_url), provider) as client:
        response = await client.post(
            "/api/v1/analyze", json={"code": "const f = (x) => x * 2;\nf(2);\n"}
        )

    body = response.json()
    assert response.status_code == 200
    assert (body["language"], body["detected"]) == ("javascript", True)
    assert [seg["kind"] for seg in body["segments"]] == ["function", "call"]
    assert provider.calls == []


async def test_analyze_reports_syntax_errors_as_data(database_url: str) -> None:
    async with api_client(api_settings(database_url), None) as client:
        response = await client.post(
            "/api/v1/analyze", json={"code": "def f(:\n", "language": "python"}
        )

    assert response.status_code == 200
    assert response.json()["syntax_errors"][0]["line"] == 1


async def test_analyze_offloads_large_snippets(database_url: str) -> None:
    code = "".join(f"value_{i} = {i}\n" for i in range(350))
    async with api_client(api_settings(database_url), None) as client:
        response = await client.post("/api/v1/analyze", json={"code": code, "language": "python"})

    assert response.status_code == 200
    assert response.json()["truncated"] is True


async def test_readyz_checks_database(database_url: str) -> None:
    async with api_client(api_settings(database_url), None) as client:
        response = await client.get("/readyz")

    assert response.status_code == 200


async def test_explain_rate_limit_returns_429_with_retry_after(database_url: str) -> None:
    settings = api_settings(database_url, rate_limit_explain_per_minute=2)
    async with api_client(settings, None) as client:
        statuses = [(await explain(client)).status_code for _ in range(3)]
        limited = await explain(client)

    assert statuses == [200, 200, 429]
    assert limited.json()["type"] == "/problems/rate-limited"
    assert 1 <= int(limited.headers["retry-after"]) <= 60


async def test_global_rate_limit_is_shared_across_routes(database_url: str) -> None:
    settings = api_settings(database_url, rate_limit_global_per_minute=2)
    async with api_client(settings, None) as client:
        models = await client.get("/api/v1/models")
        analyzed = await client.post(
            "/api/v1/analyze", json={"code": "x = 1", "language": "python"}
        )
        limited = await client.get("/api/v1/models")
        health = await client.get("/healthz")

    assert [models.status_code, analyzed.status_code, limited.status_code] == [200, 200, 429]
    assert health.status_code == 200


def _session() -> dict[str, str]:
    return {"X-Session-Id": SESSION}


def _feedback_url(explanation_id: str) -> str:
    return f"/api/v1/explanations/{explanation_id}/feedback"
