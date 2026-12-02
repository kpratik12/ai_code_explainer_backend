"""Online SQLite backup using the backup API (safe while the app is running).

Usage: `python -m app.scripts.backup [--skip-if-missing]`. Runs daily and before migrations.
Never copy the `.db` file with `cp` while the app is running.
"""

import argparse
import sqlite3
from collections.abc import Sequence
from contextlib import closing
from datetime import datetime
from pathlib import Path

import structlog

from app.core.clock import SystemClock
from app.core.config import get_settings
from app.core.logging import configure_logging
from app.db.session import sqlite_path_from_url

log = structlog.get_logger(__name__)

BACKUP_TIMESTAMP_FORMAT = "%Y%m%dT%H%M%S%fZ"
EXIT_OK = 0
EXIT_MISSING_DATABASE = 1


def backup_database(database_path: Path, backup_dir: Path, now: datetime) -> Path:
    """Write a consistent, timestamped copy of `database_path` into `backup_dir`."""
    backup_dir.mkdir(parents=True, exist_ok=True)
    target = backup_dir / f"{database_path.stem}-{now.strftime(BACKUP_TIMESTAMP_FORMAT)}.db"
    with (
        closing(sqlite3.connect(database_path)) as source,
        closing(sqlite3.connect(target)) as destination,
    ):
        source.backup(destination)
    return target


def prune_backups(database_path: Path, backup_dir: Path, *, keep: int) -> list[Path]:
    """Delete all but the newest `keep` backups of this database. Returns deleted paths."""
    backups = sorted(backup_dir.glob(f"{database_path.stem}-*.db"))
    expired = backups[:-keep] if len(backups) > keep else []
    for path in expired:
        path.unlink()
    return expired


def main(argv: Sequence[str] | None = None) -> int:
    """Back up the configured database and prune old backups."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--skip-if-missing", action="store_true")
    args = parser.parse_args(argv)
    settings = get_settings()
    configure_logging(settings)

    database_path = sqlite_path_from_url(settings.database_url)
    if database_path is None or not database_path.exists():
        log.info("backup.skipped", reason="database_missing")
        return EXIT_OK if args.skip_if_missing else EXIT_MISSING_DATABASE

    target = backup_database(database_path, settings.backup_dir, SystemClock().now())
    pruned = prune_backups(database_path, settings.backup_dir, keep=settings.backup_keep)
    log.info("backup.completed", path=str(target), pruned=len(pruned))
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
