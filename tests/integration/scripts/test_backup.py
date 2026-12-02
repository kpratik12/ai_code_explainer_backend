import sqlite3
from contextlib import closing
from datetime import timedelta
from pathlib import Path

import pytest

from app.scripts import backup
from tests.conftest import FakeClock


def test_backup_writes_consistent_copy_and_prunes_old_ones(
    tmp_path: Path, database_url: str, clock: FakeClock
) -> None:
    database_path = tmp_path / "test.db"
    backup_dir = tmp_path / "backups"

    created = []
    for _ in range(3):
        created.append(backup.backup_database(database_path, backup_dir, clock.now()))
        clock.advance(timedelta(hours=1).total_seconds())
    pruned = backup.prune_backups(database_path, backup_dir, keep=2)

    assert pruned == [created[0]]
    with closing(sqlite3.connect(created[-1])) as copy:
        tables = {row[0] for row in copy.execute("SELECT name FROM sqlite_master")}
    assert "explanations" in tables


def test_main_skips_cleanly_when_database_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{(tmp_path / 'none.db').as_posix()}")
    backup.get_settings.cache_clear()
    try:
        assert backup.main(["--skip-if-missing"]) == backup.EXIT_OK
        assert backup.main([]) == backup.EXIT_MISSING_DATABASE
    finally:
        backup.get_settings.cache_clear()
