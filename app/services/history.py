"""History use cases: list a session's explanations (keyset pages) and fetch one result."""

import base64
import binascii
from dataclasses import dataclass
from datetime import UTC, datetime

from app.core.errors import NotFoundError, ValidationError
from app.db.models import UTC_FORMAT
from app.db.repositories.explanations import ExplanationRepository, HistoryCursor
from app.db.session import Database
from app.services.results import ExplanationResult, result_from_rows

CURSOR_SEPARATOR = "|"
PREVIEW_CHARS = 80
SUMMARY_CHARS = 160


@dataclass(frozen=True, slots=True)
class HistoryItem:
    """One row of a session's history."""

    result: ExplanationResult
    preview: str
    summary: str | None


@dataclass(frozen=True, slots=True)
class HistoryPage:
    """A page of history, newest first."""

    items: tuple[HistoryItem, ...]
    next_cursor: str | None


def encode_cursor(cursor: HistoryCursor) -> str:
    """Opaque, URL-safe cursor text."""
    raw = f"{cursor.created_at.strftime(UTC_FORMAT)}{CURSOR_SEPARATOR}{cursor.snippet_id}"
    return base64.urlsafe_b64encode(raw.encode()).decode().rstrip("=")


def decode_cursor(token: str) -> HistoryCursor:
    """Parse a cursor from `encode_cursor`. Raises `ValidationError` if malformed."""
    try:
        padded = token + "=" * (-len(token) % 4)
        raw = base64.urlsafe_b64decode(padded.encode()).decode()
        created_text, snippet_id = raw.split(CURSOR_SEPARATOR, 1)
        created_at = datetime.strptime(created_text, UTC_FORMAT).replace(tzinfo=UTC)
    except (binascii.Error, UnicodeDecodeError, ValueError) as exc:
        raise ValidationError("Invalid history cursor.") from exc
    return HistoryCursor(created_at=created_at, snippet_id=snippet_id)


def _preview(code: str) -> str:
    first = next((line.strip() for line in code.split("\n") if line.strip()), "")
    return first[:PREVIEW_CHARS]


class HistoryService:
    """Reads stored explanations."""

    def __init__(self, database: Database, *, history_enabled: bool) -> None:
        self._database = database
        self._history_enabled = history_enabled

    async def get(self, explanation_id: str) -> ExplanationResult:
        """One stored result by public ID. Raises `NotFoundError`."""
        async with self._database.read_session() as session:
            row = await ExplanationRepository(session).get(explanation_id)
        if row is None:
            raise NotFoundError("Explanation not found.")
        return result_from_rows(row.snippet, row)

    async def list_for_session(
        self, session_id: str, *, cursor: str | None, limit: int
    ) -> HistoryPage:
        """A page of the session's history. 404 while `FEATURE_HISTORY` is off."""
        if not self._history_enabled:
            raise NotFoundError("History is not available.")
        position = decode_cursor(cursor) if cursor else None
        async with self._database.read_session() as session:
            rows = await ExplanationRepository(session).list_for_session(
                session_id, cursor=position, limit=limit + 1
            )
        page, has_more = rows[:limit], len(rows) > limit
        items = tuple(
            HistoryItem(
                result=(result := result_from_rows(row.snippet, row)),
                preview=_preview(row.snippet.code),
                summary=result.sentences[0].text[:SUMMARY_CHARS] if result.sentences else None,
            )
            for row in page
        )
        next_cursor = (
            encode_cursor(
                HistoryCursor(
                    created_at=page[-1].snippet.created_at, snippet_id=page[-1].snippet.id
                )
            )
            if has_more and page
            else None
        )
        return HistoryPage(items=items, next_cursor=next_cursor)
