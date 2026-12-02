"""Queries for explanation feedback. Repositories never commit."""

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Feedback


class FeedbackRepository:
    """Persistence for `Feedback` rows."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    def add(self, feedback: Feedback) -> None:
        """Stage a feedback row for insert."""
        self._session.add(feedback)
