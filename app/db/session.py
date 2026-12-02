"""Async engine, SQLite PRAGMAs on every connection, and the process-wide write lock.

SQLite allows one writer at a time. Every write transaction goes through
`Database.write_session()`, which serialises writers with an `asyncio.Lock`, so request
handlers never see `database is locked`. Reads never take the lock (WAL lets them run
alongside the writer).
"""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from sqlalchemy import event
from sqlalchemy.engine import make_url
from sqlalchemy.engine.interfaces import DBAPIConnection
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import ConnectionPoolEntry

# Do not change without asking (AGENTS.md §8).
SQLITE_PRAGMAS: tuple[tuple[str, str], ...] = (
    ("journal_mode", "WAL"),
    ("synchronous", "NORMAL"),
    ("foreign_keys", "ON"),
    ("busy_timeout", "5000"),
    ("temp_store", "MEMORY"),
    ("cache_size", "-20000"),
)
_IN_MEMORY_DATABASES = {None, "", ":memory:"}


def sqlite_path_from_url(database_url: str) -> Path | None:
    """Return the database file path of a SQLite URL, or None for in-memory databases."""
    database = make_url(database_url).database
    if database in _IN_MEMORY_DATABASES or database is None:
        return None
    return Path(database)


def ensure_parent_directory(database_url: str) -> None:
    """Create the directory that will hold the SQLite file, if needed."""
    path = sqlite_path_from_url(database_url)
    if path is not None:
        path.parent.mkdir(parents=True, exist_ok=True)


def apply_sqlite_pragmas(dbapi_connection: DBAPIConnection, _record: ConnectionPoolEntry) -> None:
    """Set the production PRAGMAs on a new DB-API connection."""
    cursor = dbapi_connection.cursor()
    try:
        for name, value in SQLITE_PRAGMAS:
            cursor.execute(f"PRAGMA {name}={value}")
    finally:
        cursor.close()


def create_engine(database_url: str) -> AsyncEngine:
    """Create an async engine that applies the PRAGMAs on every new connection."""
    ensure_parent_directory(database_url)
    engine = create_async_engine(database_url)
    event.listen(engine.sync_engine, "connect", apply_sqlite_pragmas)
    return engine


class Database:
    """Owns the engine, the session factory and the single-writer lock."""

    def __init__(self, database_url: str) -> None:
        self.engine = create_engine(database_url)
        self._sessions = async_sessionmaker(self.engine, expire_on_commit=False)
        self._write_lock = asyncio.Lock()

    @asynccontextmanager
    async def read_session(self) -> AsyncIterator[AsyncSession]:
        """Yield a session for reads. Never takes the write lock."""
        async with self._sessions() as session:
            yield session

    @asynccontextmanager
    async def write_session(self) -> AsyncIterator[AsyncSession]:
        """Yield a session inside one transaction, holding the process-wide write lock.

        Commits on normal exit and rolls back on error. Keep the body short: never call the
        LLM, the network, or parse code inside it.
        """
        async with self._write_lock, self._sessions() as session, session.begin():
            yield session

    async def dispose(self) -> None:
        """Close all pooled connections."""
        await self.engine.dispose()
