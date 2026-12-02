"""ORM models. Public IDs are prefixed ULIDs stored as TEXT; timestamps are UTC ISO-8601 text."""

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import JSON, ForeignKey, Index, String, Text, UniqueConstraint
from sqlalchemy.engine import Dialect
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship
from sqlalchemy.types import TypeDecorator

UTC_FORMAT = "%Y-%m-%dT%H:%M:%S.%fZ"
ID_LENGTH = 40
SESSION_ID_LENGTH = 64
MODEL_ID_LENGTH = 128
SHA256_HEX_LENGTH = 64


class UTCDateTime(TypeDecorator[datetime]):
    """Timezone-aware datetime stored as fixed-width UTC ISO-8601 text.

    The fixed format (always microseconds, `Z` suffix) makes text order equal time order,
    which keyset pagination relies on.
    """

    impl = String(32)
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect: Dialect) -> str | None:
        """Reject naive datetimes and store as UTC text."""
        if value is None:
            return None
        if value.tzinfo is None:
            raise ValueError("Naive datetimes are not allowed; use timezone-aware UTC.")
        return value.astimezone(UTC).strftime(UTC_FORMAT)

    def process_result_value(self, value: str | None, dialect: Dialect) -> datetime | None:
        """Parse stored UTC text back into an aware datetime."""
        if value is None:
            return None
        return datetime.strptime(value, UTC_FORMAT).replace(tzinfo=UTC)

    # reason: SQLAlchemy's signature for literal processing is untyped (`Any`).
    def process_literal_param(self, value: Any, dialect: Dialect) -> str:
        """Render a literal for offline SQL generation."""
        return str(self.process_bind_param(value, dialect))

    @property
    def python_type(self) -> type[datetime]:
        """The Python type this column holds."""
        return datetime


class Base(DeclarativeBase):
    """Declarative base for all tables."""


class Snippet(Base):
    """A submitted code snippet (already redacted)."""

    __tablename__ = "snippets"

    id: Mapped[str] = mapped_column(String(ID_LENGTH), primary_key=True)
    session_id: Mapped[str | None] = mapped_column(String(SESSION_ID_LENGTH))
    language: Mapped[str] = mapped_column(String(16))
    code: Mapped[str] = mapped_column(Text)
    code_sha256: Mapped[str] = mapped_column(String(SHA256_HEX_LENGTH))
    line_count: Mapped[int]
    redaction_count: Mapped[int]
    created_at: Mapped[datetime] = mapped_column(UTCDateTime())
    # sha256(normalized_code|language|requested_model|prompt_version): one history entry per
    # session and key. NULL for rows created before migration 0002.
    request_key: Mapped[str | None] = mapped_column(String(SHA256_HEX_LENGTH))

    explanations: Mapped[list["Explanation"]] = relationship(
        back_populates="snippet", lazy="raise", passive_deletes=True
    )


class Explanation(Base):
    """One explanation result for a snippet, with the model that produced it."""

    __tablename__ = "explanations"
    __table_args__ = (UniqueConstraint("cache_key", name="uq_explanations_cache_key"),)

    id: Mapped[str] = mapped_column(String(ID_LENGTH), primary_key=True)
    snippet_id: Mapped[str] = mapped_column(
        String(ID_LENGTH), ForeignKey("snippets.id", ondelete="CASCADE"), index=True
    )
    cache_key: Mapped[str | None] = mapped_column(String(SHA256_HEX_LENGTH))
    status: Mapped[str] = mapped_column(String(16))
    model: Mapped[str | None] = mapped_column(String(MODEL_ID_LENGTH))
    requested_model: Mapped[str] = mapped_column(String(MODEL_ID_LENGTH))
    fallback_used: Mapped[bool]
    cached: Mapped[bool]
    prompt_version: Mapped[str] = mapped_column(String(32))
    confidence: Mapped[str | None] = mapped_column(String(8))
    degraded_reason: Mapped[str | None] = mapped_column(String(32))
    # reason: JSON columns hold validated Pydantic dumps; SQLAlchemy types them as Any.
    explanation_json: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    analysis_json: Mapped[dict[str, Any]] = mapped_column(JSON)
    input_tokens: Mapped[int]
    output_tokens: Mapped[int]
    latency_ms: Mapped[int]
    created_at: Mapped[datetime] = mapped_column(UTCDateTime())

    snippet: Mapped[Snippet] = relationship(back_populates="explanations", lazy="raise")


class Feedback(Base):
    """User feedback on an explanation."""

    __tablename__ = "feedback"

    id: Mapped[str] = mapped_column(String(ID_LENGTH), primary_key=True)
    explanation_id: Mapped[str] = mapped_column(
        String(ID_LENGTH), ForeignKey("explanations.id", ondelete="CASCADE"), index=True
    )
    session_id: Mapped[str | None] = mapped_column(String(SESSION_ID_LENGTH))
    rating: Mapped[str] = mapped_column(String(8))
    comment: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime())


Index(
    "ix_snippets_session_id_created_at",
    Snippet.session_id,
    Snippet.created_at.desc(),
    Snippet.id.desc(),
)
Index("ix_snippets_created_at", Snippet.created_at)
Index("ix_snippets_session_id_request_key", Snippet.session_id, Snippet.request_key)
