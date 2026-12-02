"""One history entry per session, code, language and requested model."""

import asyncio

import httpx

from app.llm.adapters.fake import FakeProvider, FakeResponse
from tests.api_helpers import CODE, SESSION, api_client, api_settings, explain, recording
from tests.conftest import FakeClock

MODEL_B = "test/model-b"
OTHER_SESSION = "another-session-01"
HISTORY = "/api/v1/explanations"


async def _history_ids(client: httpx.AsyncClient, session: str = SESSION) -> list[str]:
    response = await client.get(HISTORY, headers={"X-Session-Id": session})
    return [item["id"] for item in response.json()["items"]]


def _history_settings(database_url: str) -> object:
    return api_settings(database_url, feature_history=True)


async def test_same_code_and_model_reuses_the_entry_and_moves_it_to_the_top(
    database_url: str,
) -> None:
    clock = FakeClock()
    provider = recording("explain_ok")
    async with api_client(_history_settings(database_url), provider, clock) as client:
        first = (await explain(client)).json()
        clock.advance(60)
        other = (await explain(client, code="x = 1\n")).json()
        clock.advance(60)
        again = await explain(client, code=CODE + "   \n\n")
        ids = await _history_ids(client)

    assert again.status_code == 200
    assert again.json()["id"] == first["id"]
    assert again.json()["meta"]["cached"] is True
    assert again.json()["created_at"] > first["created_at"]
    assert ids == [first["id"], other["id"]]
    assert len(provider.calls) == 2  # CODE and "x = 1"; the repeat makes no LLM call


async def test_different_model_gets_its_own_entry(database_url: str) -> None:
    async with api_client(_history_settings(database_url), recording("explain_ok")) as client:
        first = (await explain(client)).json()
        second = (await explain(client, model=MODEL_B)).json()
        ids = await _history_ids(client)

    assert second["id"] != first["id"]
    assert sorted(ids) == sorted([first["id"], second["id"]])


async def test_other_sessions_keep_their_own_entries(database_url: str) -> None:
    async with api_client(_history_settings(database_url), recording("explain_ok")) as client:
        mine = (await explain(client)).json()
        theirs = (await explain(client, session=OTHER_SESSION)).json()
        my_ids = await _history_ids(client)
        their_ids = await _history_ids(client, OTHER_SESSION)

    assert theirs["id"] != mine["id"]
    assert my_ids == [mine["id"]]
    assert their_ids == [theirs["id"]]


async def test_degraded_entry_is_retried_and_updated_in_place(database_url: str) -> None:
    ok = recording("explain_ok").responses["*"][0]
    provider = FakeProvider(responses={"*": [FakeResponse(error="bad_request"), ok]})
    async with api_client(_history_settings(database_url), provider) as client:
        first = (await explain(client)).json()
        second = (await explain(client)).json()
        ids = await _history_ids(client)
        stored = (await client.get(f"{HISTORY}/{first['id']}")).json()

    assert first["status"] == "degraded"
    assert second["id"] == first["id"]
    assert second["status"] == "ok"
    assert stored["status"] == "ok"
    assert ids == [first["id"]]
    assert len(provider.calls) == 2


async def test_concurrent_identical_requests_share_one_entry(database_url: str) -> None:
    async with api_client(_history_settings(database_url), None) as client:
        responses = await asyncio.gather(*(explain(client) for _ in range(5)))
        ids = await _history_ids(client)

    assert {response.json()["id"] for response in responses} == set(ids)
    assert len(ids) == 1


async def test_requests_without_a_session_are_not_deduplicated(database_url: str) -> None:
    async with api_client(_history_settings(database_url), recording("explain_ok")) as client:
        payload = {"code": CODE, "language": "python"}
        first = (await client.post(HISTORY, json=payload)).json()
        second = (await client.post(HISTORY, json=payload)).json()

    assert first["id"] != second["id"]
    assert second["meta"]["cached"] is True
