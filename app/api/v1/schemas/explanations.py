"""Explanation, history and feedback API schemas."""

from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.api.v1.schemas.analysis import (
    CodeText,
    LanguageName,
    SegmentSchema,
    SymbolsSchema,
)
from app.services.feedback import FeedbackResult
from app.services.history import HistoryItem, HistoryPage
from app.services.optimize import OptimizationResult
from app.services.results import ExplanationMeta, ExplanationResult

SESSION_ID_PATTERN = r"^[A-Za-z0-9_-]{8,64}$"
MAX_MODEL_ID_LENGTH = 128
MAX_COMMENT_LENGTH = 1_000
SessionId = Annotated[str, StringConstraints(pattern=SESSION_ID_PATTERN)]


class ExplainRequest(BaseModel):
    """Code to explain. `model` must be an enabled ID from GET /models (default if omitted)."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    code: CodeText
    language: LanguageName | None = None
    model: str | None = Field(default=None, min_length=1, max_length=MAX_MODEL_ID_LENGTH)


class SentenceSchema(BaseModel):
    """One sentence, linked to segments by ID (look ranges up in `segments`)."""

    text: str
    segment_ids: list[str]
    identifiers: list[str]


class ExplanationMetaSchema(BaseModel):
    """Which model answered. `model` is null when no LLM answer was used (degraded)."""

    model: str | None
    requested_model: str
    fallback_used: bool
    prompt_version: str
    cached: bool
    redactions: int

    @classmethod
    def from_meta(cls, meta: ExplanationMeta, redactions: int) -> "ExplanationMetaSchema":
        """Map service metadata to the API contract."""
        return cls(
            model=meta.model,
            requested_model=meta.requested_model,
            fallback_used=meta.fallback_used,
            prompt_version=meta.prompt_version,
            cached=meta.cached,
            redactions=redactions,
        )


class ExplanationResponse(BaseModel):
    """An explanation result (also returned for degraded, AST-only results)."""

    id: str
    snippet_id: str
    status: Literal["ok", "low_confidence", "degraded"]
    degraded_reason: (
        Literal["llm_not_configured", "llm_unavailable", "llm_error", "invalid_output"] | None
    )
    language: LanguageName
    code: str = Field(description="The stored code, with secrets redacted.")
    sentences: list[SentenceSchema]
    confidence: Literal["high", "medium", "low"] | None
    assumptions: list[str]
    segments: list[SegmentSchema]
    symbols: SymbolsSchema
    meta: ExplanationMetaSchema
    created_at: datetime

    @classmethod
    def from_result(cls, result: ExplanationResult) -> "ExplanationResponse":
        """Map a service result to the API contract."""
        analysis = result.analysis
        return cls(
            id=result.id,
            snippet_id=result.snippet_id,
            status=result.status,
            degraded_reason=result.degraded_reason,
            language=result.language,
            code=result.code,
            sentences=[SentenceSchema.model_validate(s.model_dump()) for s in result.sentences],
            confidence=result.confidence,
            assumptions=list(result.assumptions),
            segments=[SegmentSchema.model_validate(s.model_dump()) for s in analysis.segments],
            symbols=SymbolsSchema.model_validate(analysis.symbols.model_dump()),
            meta=ExplanationMetaSchema(
                model=result.meta.model,
                requested_model=result.meta.requested_model,
                fallback_used=result.meta.fallback_used,
                prompt_version=result.meta.prompt_version,
                cached=result.meta.cached,
                redactions=result.redaction_count,
            ),
            created_at=result.created_at,
        )


class HistoryItemSchema(BaseModel):
    """A history row."""

    id: str
    created_at: datetime
    language: LanguageName
    status: Literal["ok", "low_confidence", "degraded"]
    model: str | None
    requested_model: str
    fallback_used: bool
    preview: str = Field(description="First non-empty line of the (redacted) code.")
    summary: str | None = Field(description="Start of the first sentence, if any.")

    @classmethod
    def from_item(cls, item: HistoryItem) -> "HistoryItemSchema":
        """Map a history item to the API contract."""
        result = item.result
        return cls(
            id=result.id,
            created_at=result.created_at,
            language=result.language,
            status=result.status,
            model=result.meta.model,
            requested_model=result.meta.requested_model,
            fallback_used=result.meta.fallback_used,
            preview=item.preview,
            summary=item.summary,
        )


class HistoryResponse(BaseModel):
    """A page of history, newest first. Pass `next_cursor` as `cursor` for the next page."""

    items: list[HistoryItemSchema]
    next_cursor: str | None

    @classmethod
    def from_page(cls, page: HistoryPage) -> "HistoryResponse":
        """Map a history page to the API contract."""
        return cls(
            items=[HistoryItemSchema.from_item(item) for item in page.items],
            next_cursor=page.next_cursor,
        )


class OptimizeRequest(BaseModel):
    """Which model to ask. `model` must be an enabled ID from GET /models (default if omitted)."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    model: str | None = Field(default=None, min_length=1, max_length=MAX_MODEL_ID_LENGTH)


class OptimizationResponse(BaseModel):
    """An AI-suggested rewrite of an explained snippet. Not verified: it is never executed."""

    explanation_id: str
    status: Literal["ok", "low_confidence", "degraded"]
    degraded_reason: (
        Literal["llm_not_configured", "llm_unavailable", "llm_error", "invalid_output"] | None
    )
    language: LanguageName
    original_code: str = Field(description="The stored code, with secrets redacted.")
    optimized_code: str | None = Field(
        description="The suggestion; null when degraded. It parsed and kept every definition."
    )
    changes: list[str] = Field(description="What changed, as plain text with inline code.")
    confidence: Literal["high", "medium", "low"] | None
    assumptions: list[str]
    meta: ExplanationMetaSchema

    @classmethod
    def from_result(cls, result: OptimizationResult) -> "OptimizationResponse":
        """Map a service result to the API contract."""
        return cls(
            explanation_id=result.explanation_id,
            status=result.status,
            degraded_reason=result.degraded_reason,
            language=result.language,
            original_code=result.original_code,
            optimized_code=result.optimized_code,
            changes=list(result.changes),
            confidence=result.confidence,
            assumptions=list(result.assumptions),
            meta=ExplanationMetaSchema.from_meta(result.meta, result.redaction_count),
        )


class FeedbackRequest(BaseModel):
    """Thumbs up/down with an optional comment."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    rating: Literal["up", "down"]
    comment: str | None = Field(default=None, max_length=MAX_COMMENT_LENGTH)


class FeedbackResponse(BaseModel):
    """Stored feedback."""

    id: str
    explanation_id: str
    rating: Literal["up", "down"]
    created_at: datetime

    @classmethod
    def from_result(cls, result: FeedbackResult) -> "FeedbackResponse":
        """Map a feedback result to the API contract."""
        return cls(
            id=result.id,
            explanation_id=result.explanation_id,
            rating=result.rating,
            created_at=result.created_at,
        )
