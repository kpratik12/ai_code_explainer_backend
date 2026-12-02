"""Explanation result types returned by services, and mapping from stored rows."""

from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from app.analysis.base import CodeAnalysis, Language
from app.db.models import Explanation, Snippet
from app.llm.schemas import Confidence, ExplanationOutput, SentenceOutput

ExplanationStatus = Literal["ok", "low_confidence", "degraded"]
DegradedReason = Literal["llm_not_configured", "llm_unavailable", "llm_error", "invalid_output"]


@dataclass(frozen=True, slots=True)
class ExplanationMeta:
    """Which model answered and how."""

    model: str | None
    requested_model: str
    fallback_used: bool
    prompt_version: str
    cached: bool


@dataclass(frozen=True, slots=True)
class ExplanationResult:
    """A stored explanation as returned to the API layer."""

    id: str
    snippet_id: str
    status: ExplanationStatus
    degraded_reason: DegradedReason | None
    language: Language
    code: str
    sentences: tuple[SentenceOutput, ...]
    confidence: Confidence | None
    assumptions: tuple[str, ...]
    analysis: CodeAnalysis
    meta: ExplanationMeta
    redaction_count: int
    created_at: datetime


def result_from_rows(snippet: Snippet, explanation: Explanation) -> ExplanationResult:
    """Rebuild a result from its stored snippet and explanation rows."""
    output = (
        ExplanationOutput.model_validate(explanation.explanation_json)
        if explanation.explanation_json is not None
        else None
    )
    analysis = CodeAnalysis.model_validate(explanation.analysis_json)
    return ExplanationResult(
        id=explanation.id,
        snippet_id=snippet.id,
        status=_status(explanation.status),
        degraded_reason=_degraded_reason(explanation.degraded_reason),
        language=analysis.language,
        code=snippet.code,
        sentences=tuple(output.sentences) if output else (),
        confidence=output.confidence if output else None,
        assumptions=tuple(output.assumptions) if output else (),
        analysis=analysis,
        meta=ExplanationMeta(
            model=explanation.model,
            requested_model=explanation.requested_model,
            fallback_used=explanation.fallback_used,
            prompt_version=explanation.prompt_version,
            cached=explanation.cached,
        ),
        redaction_count=snippet.redaction_count,
        created_at=explanation.created_at,
    )


def _status(value: str) -> ExplanationStatus:
    match value:
        case "ok" | "low_confidence" | "degraded":
            return value
        case _:
            raise ValueError(f"Unknown stored status {value!r}")


def _degraded_reason(value: str | None) -> DegradedReason | None:
    match value:
        case None | "llm_not_configured" | "llm_unavailable" | "llm_error" | "invalid_output":
            return value
        case _:
            raise ValueError(f"Unknown stored degraded reason {value!r}")
