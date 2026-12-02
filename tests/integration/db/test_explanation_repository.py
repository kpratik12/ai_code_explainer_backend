import pytest
from sqlalchemy.exc import IntegrityError

from app.db.repositories.explanations import ExplanationRepository, HistoryCursor
from app.db.session import Database
from tests.conftest import FakeClock
from tests.factories import make_explanation, make_snippet

SESSION = "session-history-01"


async def _insert(
    database: Database, clock: FakeClock, *, session_id: str = SESSION, cache_key: str | None = None
) -> str:
    clock.advance(1)
    snippet = make_snippet(clock.now(), session_id=session_id)
    explanation = make_explanation(snippet, clock.now(), cache_key=cache_key)
    async with database.write_session() as session:
        ExplanationRepository(session).add(snippet, explanation)
    return explanation.id


async def test_get_returns_explanation_with_snippet(database: Database, clock: FakeClock) -> None:
    explanation_id = await _insert(database, clock)

    async with database.read_session() as session:
        found = await ExplanationRepository(session).get(explanation_id)

    assert found is not None
    assert found.snippet.session_id == SESSION
    assert found.created_at == clock.now()


async def test_get_unknown_id_returns_none(database: Database) -> None:
    async with database.read_session() as session:
        assert await ExplanationRepository(session).get("exp_missing") is None


async def test_cache_key_lookup_and_uniqueness(database: Database, clock: FakeClock) -> None:
    await _insert(database, clock, cache_key="k" * 64)

    async with database.read_session() as session:
        repository = ExplanationRepository(session)
        found = await repository.get_by_cache_key("k" * 64)
        owner = await repository.cache_key_owner("k" * 64)
    with pytest.raises(IntegrityError):
        await _insert(database, clock, cache_key="k" * 64)

    assert found is not None
    assert owner == found.id


async def test_history_pages_newest_first_with_keyset_cursor(
    database: Database, clock: FakeClock
) -> None:
    inserted = [await _insert(database, clock) for _ in range(5)]
    await _insert(database, clock, session_id="someone-else-01")

    async with database.read_session() as session:
        repository = ExplanationRepository(session)
        first_page = await repository.list_for_session(SESSION, cursor=None, limit=2)
        last = first_page[-1].snippet
        cursor = HistoryCursor(created_at=last.created_at, snippet_id=last.id)
        second_page = await repository.list_for_session(SESSION, cursor=cursor, limit=10)

    assert [row.id for row in first_page] == inserted[::-1][:2]
    assert [row.id for row in second_page] == inserted[::-1][2:]
