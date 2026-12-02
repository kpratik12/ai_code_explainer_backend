"""Alembic environment: async SQLite engine, batch mode on (SQLite cannot ALTER most columns)."""

import asyncio

from alembic import context
from sqlalchemy import event
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from app.core.config import get_settings
from app.db.models import Base
from app.db.session import apply_sqlite_pragmas, ensure_parent_directory

target_metadata = Base.metadata


def _database_url() -> str:
    # Tests pass the URL explicitly; otherwise it comes from Settings.
    return context.config.get_main_option("sqlalchemy.url") or get_settings().database_url


def _run_offline() -> None:
    context.configure(
        url=_database_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        render_as_batch=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def _run_with_connection(connection: Connection) -> None:
    context.configure(connection=connection, target_metadata=target_metadata, render_as_batch=True)
    with context.begin_transaction():
        context.run_migrations()


async def _run_online() -> None:
    database_url = _database_url()
    ensure_parent_directory(database_url)
    engine = create_async_engine(database_url, poolclass=NullPool)
    event.listen(engine.sync_engine, "connect", apply_sqlite_pragmas)
    async with engine.connect() as connection:
        await connection.run_sync(_run_with_connection)
    await engine.dispose()


if context.is_offline_mode():
    _run_offline()
else:
    asyncio.run(_run_online())
