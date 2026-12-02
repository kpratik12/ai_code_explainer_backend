"""Daily maintenance: delete expired snippets, `PRAGMA optimize`, WAL checkpoint.

Usage: `python -m app.scripts.retention [--vacuum]`. Schedule daily (e.g. host cron running
`docker compose exec api python -m app.scripts.retention`). `--vacuum` is for planned
maintenance windows only.
"""

import argparse
import asyncio
from collections.abc import Sequence

from app.core.clock import SystemClock
from app.core.config import Settings, get_settings
from app.core.logging import configure_logging
from app.db.session import Database
from app.services.retention import RetentionService


async def run_retention(settings: Settings, *, vacuum: bool) -> int:
    """Purge expired snippets and tidy the database. Returns the number deleted."""
    database = Database(settings.database_url)
    try:
        service = RetentionService(
            database,
            SystemClock(),
            retention_days=settings.retention_days,
            batch_size=settings.retention_batch_size,
        )
        report = await service.purge_expired()
        await service.tidy(vacuum=vacuum)
        return report.deleted_snippets
    finally:
        await database.dispose()


def main(argv: Sequence[str] | None = None) -> int:
    """Entry point for the daily retention job."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--vacuum", action="store_true")
    args = parser.parse_args(argv)
    settings = get_settings()
    configure_logging(settings)
    asyncio.run(run_retention(settings, vacuum=args.vacuum))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
