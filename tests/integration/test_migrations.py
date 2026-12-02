from pathlib import Path

from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import create_engine, inspect

from app.db.models import Base
from tests.conftest import alembic_config, sqlite_url


def _sync_url(path: Path) -> str:
    return f"sqlite:///{path.as_posix()}"


def test_migrations_upgrade_downgrade_upgrade_on_fresh_file(tmp_path: Path) -> None:
    db_path = tmp_path / "verify.db"
    config = alembic_config(sqlite_url(db_path))

    command.upgrade(config, "head")
    command.downgrade(config, "-1")
    command.upgrade(config, "head")

    engine = create_engine(_sync_url(db_path))
    tables = set(inspect(engine).get_table_names())
    engine.dispose()
    assert {"snippets", "explanations", "feedback", "alembic_version"} <= tables


def test_migrated_schema_matches_orm_models(tmp_path: Path) -> None:
    db_path = tmp_path / "compare.db"
    command.upgrade(alembic_config(sqlite_url(db_path)), "head")

    engine = create_engine(_sync_url(db_path))
    with engine.connect() as connection:
        diff = compare_metadata(MigrationContext.configure(connection), Base.metadata)
    engine.dispose()

    assert diff == []
