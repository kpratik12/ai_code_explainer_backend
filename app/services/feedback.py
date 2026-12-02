"""Feedback use case: thumbs up/down with an optional (redacted) comment."""

from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from app.core.clock import Clock
from app.core.errors import NotFoundError
from app.core.ids import new_id
from app.core.security import redact_secrets
from app.db.models import Feedback
from app.db.repositories.explanations import ExplanationRepository
from app.db.repositories.feedback import FeedbackRepository
from app.db.session import Database

Rating = Literal["up", "down"]


@dataclass(frozen=True, slots=True)
class FeedbackCommand:
    """Feedback submitted for one explanation."""

    explanation_id: str
    rating: Rating
    comment: str | None
    session_id: str | None


@dataclass(frozen=True, slots=True)
class FeedbackResult:
    """The stored feedback."""

    id: str
    explanation_id: str
    rating: Rating
    created_at: datetime


class FeedbackService:
    """Stores feedback. 404 while `FEATURE_FEEDBACK` is off or the explanation is unknown."""

    def __init__(self, database: Database, clock: Clock, *, feedback_enabled: bool) -> None:
        self._database = database
        self._clock = clock
        self._feedback_enabled = feedback_enabled

    async def submit(self, command: FeedbackCommand) -> FeedbackResult:
        """Validate the target and store the feedback (comment redacted first)."""
        if not self._feedback_enabled:
            raise NotFoundError("Feedback is not available.")
        now = self._clock.now()
        comment = redact_secrets(command.comment).text if command.comment else None
        feedback = Feedback(
            id=new_id("fbk", now),
            explanation_id=command.explanation_id,
            session_id=command.session_id,
            rating=command.rating,
            comment=comment,
            created_at=now,
        )
        async with self._database.write_session() as session:
            if await ExplanationRepository(session).get(command.explanation_id) is None:
                raise NotFoundError("Explanation not found.")
            FeedbackRepository(session).add(feedback)
        return FeedbackResult(
            id=feedback.id,
            explanation_id=feedback.explanation_id,
            rating=command.rating,
            created_at=now,
        )
