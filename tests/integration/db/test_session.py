import asyncio

import pytest
from sqlalchemy import text

from app.db.repositories.explanations import ExplanationRepository
from app.db.session import Database
from tests.conftest import FakeClock
from tests.factories import make_explanation, make_snippet

CONCURRENT_WRITES = 20


@pytest.mark.parametrize(
    ("pragma", "expected"),
    [
        ("journal_mode", "wal"),
        ("synchronous", 1),
        ("foreign_keys", 1),
        ("busy_timeout", 5000),
        ("temp_store", 2),
        ("cache_size", -20000),
    ],
)
async def test_every_connection_gets_production_pragmas(
    database: Database, pragma: str, expected: object
) -> None:
    async with database.read_session() as session:
        value = (await session.execute(text(f"PRAGMA {pragma}"))).scalar_one()

    assert value == expected


async def test_concurrent_writes_never_raise_database_locked(
    database: Database, clock: FakeClock
) -> None:
    async def write_one(index: int) -> None:
        clock.advance(index)
        now = clock.now()
        snippet = make_snippet(now)
        async with database.write_session() as session:
            ExplanationRepository(session).add(snippet, make_explanation(snippet, now))

    await asyncio.gather(*(write_one(index) for index in range(CONCURRENT_WRITES)))

    async with database.read_session() as session:
        count = (await session.execute(text("SELECT count(*) FROM explanations"))).scalar_one()
    assert count == CONCURRENT_WRITES


async def test_write_session_rolls_back_on_error(database: Database, clock: FakeClock) -> None:
    snippet = make_snippet(clock.now())

    async def write_then_fail() -> None:
        async with database.write_session() as session:
            ExplanationRepository(session).add(snippet, make_explanation(snippet, clock.now()))
            await session.flush()
            raise RuntimeError("abort")

    with pytest.raises(RuntimeError):
        await write_then_fail()

    async with database.read_session() as session:
        count = (await session.execute(text("SELECT count(*) FROM snippets"))).scalar_one()
    assert count == 0
