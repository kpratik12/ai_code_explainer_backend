"""Retention job: delete old snippets in short batches, then tidy the database."""

from dataclasses import dataclass
from datetime import timedelta

import structlog

from app.core.clock import Clock
from app.db.repositories.maintenance import MaintenanceRepository
from app.db.session import Database

log = structlog.get_logger(__name__)


@dataclass(frozen=True, slots=True)
class RetentionReport:
    """Outcome of one retention run."""

    deleted_snippets: int
    batches: int


class RetentionService:
    """Deletes snippets older than the retention window (explanations cascade)."""

    def __init__(
        self, database: Database, clock: Clock, *, retention_days: int, batch_size: int
    ) -> None:
        self._database = database
        self._clock = clock
        self._retention = timedelta(days=retention_days)
        self._batch_size = batch_size

    async def purge_expired(self) -> RetentionReport:
        """Delete expired snippets, one short write transaction per batch."""
        cutoff = self._clock.now() - self._retention
        deleted_total = 0
        batches = 0
        while True:
            async with self._database.write_session() as session:
                deleted = await MaintenanceRepository(session).delete_snippets_before(
                    cutoff, limit=self._batch_size
                )
            batches += 1
            deleted_total += deleted
            if deleted < self._batch_size:
                break
        log.info("retention.purged", deleted_snippets=deleted_total, batches=batches)
        return RetentionReport(deleted_snippets=deleted_total, batches=batches)

    async def tidy(self, *, vacuum: bool) -> None:
        """Run `PRAGMA optimize`, checkpoint the WAL and optionally `VACUUM`."""
        async with self._database.read_session() as session:
            repository = MaintenanceRepository(session)
            await repository.optimize()
            await repository.checkpoint_wal()
            if vacuum:
                await repository.vacuum()
        log.info("retention.tidied", vacuum=vacuum)
