"""Shared test fixtures. Tests never touch the network or the real Groq API."""

from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from alembic import command
from alembic.config import Config
from fastapi import FastAPI

from app.core.config import BACKEND_ROOT, Settings
from app.db.session import Database

FIXED_NOW = datetime(2026, 1, 15, 12, 0, 0, tzinfo=UTC)


class FakeClock:
    """Deterministic clock for tests; advance it explicitly."""

    def __init__(self, start: datetime = FIXED_NOW) -> None:
        self.current = start

    def now(self) -> datetime:
        """Return the frozen current time."""
        return self.current

    def advance(self, seconds: float) -> None:
        """Move time forward."""
        self.current += timedelta(seconds=seconds)


def make_settings(**overrides: object) -> Settings:
    """Build test settings with no API key and no env-file influence."""
    defaults: dict[str, object] = {"app_env": "test", "log_format": "console", "groq_api_key": None}
    defaults.update(overrides)
    return Settings.model_validate(defaults)


def sqlite_url(path: Path) -> str:
    """Return an aiosqlite URL for a file path."""
    return f"sqlite+aiosqlite:///{path.as_posix()}"


def alembic_config(database_url: str) -> Config:
    """Alembic config pointing at a specific database."""
    config = Config(str(BACKEND_ROOT / "alembic.ini"))
    config.set_main_option("sqlalchemy.url", database_url)
    return config


@pytest.fixture
def clock() -> FakeClock:
    """A frozen clock."""
    return FakeClock()


@pytest.fixture
def database_url(tmp_path: Path) -> str:
    """A real SQLite file in tmp_path with all migrations applied (never :memory:)."""
    url = sqlite_url(tmp_path / "test.db")
    command.upgrade(alembic_config(url), "head")
    return url


@pytest.fixture
def settings(database_url: str, tmp_path: Path) -> Settings:
    """Default test settings backed by a migrated temp database."""
    return make_settings(database_url=database_url, backup_dir=tmp_path / "backups")


@pytest.fixture
async def database(database_url: str) -> AsyncIterator[Database]:
    """A `Database` on the migrated temp file, with production PRAGMAs."""
    db = Database(database_url)
    try:
        yield db
    finally:
        await db.dispose()


async def client_for(app: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
    """Run the app's lifespan and yield an in-process HTTP client."""
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            yield client
