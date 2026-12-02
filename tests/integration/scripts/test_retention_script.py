from datetime import timedelta

import pytest

from app.db.repositories.explanations import ExplanationRepository
from app.db.session import Database
from app.scripts import retention
from tests.conftest import FakeClock, make_settings
from tests.factories import make_explanation, make_snippet


async def test_run_retention_deletes_expired_rows(database_url: str, clock: FakeClock) -> None:
    old = clock.now() - timedelta(days=400)
    database = Database(database_url)
    snippet = make_snippet(old)
    async with database.write_session() as session:
        ExplanationRepository(session).add(snippet, make_explanation(snippet, old))
    await database.dispose()

    deleted = await retention.run_retention(make_settings(database_url=database_url), vacuum=False)

    assert deleted == 1


def test_main_runs_against_configured_database(
    database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DATABASE_URL", database_url)
    retention.get_settings.cache_clear()
    try:
        assert retention.main(["--vacuum"]) == 0
    finally:
        retention.get_settings.cache_clear()
