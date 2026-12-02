"""Health, retention and housekeeping statements. Repositories never commit."""

from datetime import datetime

from sqlalchemy import delete, select, text
from sqlalchemy.engine import CursorResult
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Snippet


class MaintenanceRepository:
    """Database-level operations that are not tied to one aggregate."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def ping(self) -> bool:
        """Return True if the database answers a trivial query."""
        answer = (await self._session.execute(select(1))).scalar_one()
        return bool(answer == 1)

    async def delete_snippets_before(self, cutoff: datetime, *, limit: int) -> int:
        """Delete up to `limit` of the oldest snippets created before `cutoff`.

        Explanations and feedback go with them via `ON DELETE CASCADE`.
        """
        oldest_ids = (
            select(Snippet.id)
            .where(Snippet.created_at < cutoff)
            .order_by(Snippet.created_at)
            .limit(limit)
            .scalar_subquery()
        )
        result = await self._session.execute(delete(Snippet).where(Snippet.id.in_(oldest_ids)))
        return result.rowcount if isinstance(result, CursorResult) else 0

    async def optimize(self) -> None:
        """Run `PRAGMA optimize` (cheap; refreshes planner statistics)."""
        await self._session.execute(text("PRAGMA optimize"))

    async def checkpoint_wal(self) -> None:
        """Fold the WAL back into the main file and truncate it."""
        await self._session.execute(text("PRAGMA wal_checkpoint(TRUNCATE)"))

    async def vacuum(self) -> None:
        """Rebuild the database file. Maintenance script only, never during requests."""
        await self._session.execute(text("VACUUM"))
