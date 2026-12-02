from pathlib import Path

import pytest

from app.core.errors import ServiceUnavailableError
from app.db.session import Database
from app.services.health import HealthService
from tests.conftest import sqlite_url


async def test_ready_when_database_answers(database: Database) -> None:
    await HealthService(database).check_ready()


async def test_not_ready_when_database_cannot_be_opened(tmp_path: Path) -> None:
    directory_not_file = tmp_path / "db-dir"
    directory_not_file.mkdir()
    database = Database(sqlite_url(directory_not_file))

    with pytest.raises(ServiceUnavailableError):
        await HealthService(database).check_ready()
    await database.dispose()
