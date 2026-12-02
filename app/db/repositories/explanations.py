"""Queries for snippets and their explanations. Repositories never commit."""

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import inspect, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload

from app.db.models import Explanation, Snippet

# Identity columns an overwrite must never change.
_KEPT_COLUMNS = frozenset({"id", "snippet_id", "session_id", "request_key"})


def _copy_columns(target: object, source: object, columns: list[str]) -> None:
    for column in columns:
        if column not in _KEPT_COLUMNS:
            setattr(target, column, getattr(source, column))


@dataclass(frozen=True, slots=True)
class HistoryCursor:
    """Keyset position: the (created_at, id) of the last snippet on the previous page."""

    created_at: datetime
    snippet_id: str


class ExplanationRepository:
    """Persistence for `Snippet` + `Explanation` aggregates."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    def add(self, snippet: Snippet, explanation: Explanation) -> None:
        """Stage a new snippet and its explanation for insert."""
        self._session.add_all([snippet, explanation])

    @staticmethod
    def overwrite(existing: Explanation, snippet: Snippet, explanation: Explanation) -> None:
        """Copy every column of a freshly built snippet/explanation onto an existing entry,
        keeping the existing IDs (so the history entry and its URL stay the same)."""
        _copy_columns(existing.snippet, snippet, inspect(Snippet).column_attrs.keys())
        _copy_columns(existing, explanation, inspect(Explanation).column_attrs.keys())

    async def get(self, explanation_id: str) -> Explanation | None:
        """Return the explanation with its snippet eagerly loaded, or None."""
        statement = (
            select(Explanation)
            .options(joinedload(Explanation.snippet))
            .where(Explanation.id == explanation_id)
        )
        return (await self._session.execute(statement)).scalar_one_or_none()

    async def get_by_cache_key(self, cache_key: str) -> Explanation | None:
        """Return the canonical explanation stored under `cache_key`, or None."""
        statement = (
            select(Explanation)
            .options(joinedload(Explanation.snippet))
            .where(Explanation.cache_key == cache_key)
        )
        return (await self._session.execute(statement)).scalar_one_or_none()

    async def cache_key_owner(self, cache_key: str) -> str | None:
        """ID of the explanation that owns `cache_key`, if any (call under the write lock)."""
        statement = select(Explanation.id).where(Explanation.cache_key == cache_key)
        return (await self._session.execute(statement)).scalar_one_or_none()

    async def find_session_entry(self, session_id: str, request_key: str) -> Explanation | None:
        """The newest history entry for this session and request key, snippet loaded."""
        statement = (
            select(Explanation)
            .join(Explanation.snippet)
            .options(joinedload(Explanation.snippet))
            .where(Snippet.session_id == session_id, Snippet.request_key == request_key)
            .order_by(Snippet.created_at.desc(), Snippet.id.desc())
            .limit(1)
        )
        return (await self._session.execute(statement)).scalar_one_or_none()

    async def list_for_session(
        self, session_id: str, *, cursor: HistoryCursor | None, limit: int
    ) -> list[Explanation]:
        """Return a page of a session's history, newest first (keyset, never OFFSET)."""
        statement = (
            select(Explanation)
            .join(Explanation.snippet)
            .options(joinedload(Explanation.snippet))
            .where(Snippet.session_id == session_id)
            .order_by(Snippet.created_at.desc(), Snippet.id.desc())
            .limit(limit)
        )
        if cursor is not None:
            statement = statement.where(
                tuple_(Snippet.created_at, Snippet.id) < (cursor.created_at, cursor.snippet_id)
            )
        return list((await self._session.execute(statement)).scalars().all())
