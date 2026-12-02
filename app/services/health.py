"""Readiness checks."""

import structlog
from sqlalchemy.exc import SQLAlchemyError

from app.core.errors import ServiceUnavailableError
from app.db.repositories.maintenance import MaintenanceRepository
from app.db.session import Database

log = structlog.get_logger(__name__)


class HealthService:
    """Checks that the database answers. The model registry is validated at startup."""

    def __init__(self, database: Database) -> None:
        self._database = database

    async def check_ready(self) -> None:
        """Raise `ServiceUnavailableError` if the database is not reachable."""
        try:
            async with self._database.read_session() as session:
                ready = await MaintenanceRepository(session).ping()
        except SQLAlchemyError as exc:
            log.warning("readiness.database_failed", error_type=type(exc).__name__)
            ready = False
        if not ready:
            raise ServiceUnavailableError("The database is not ready.")
