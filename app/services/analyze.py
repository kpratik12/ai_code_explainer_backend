"""Preprocessing shared by every code path: limits → newlines → redaction → language → AST."""

from dataclasses import dataclass

import anyio.to_thread

from app.analysis import analyzer_for
from app.analysis.base import CodeAnalysis, Language, normalize_newlines
from app.analysis.detect import detect_language
from app.core.errors import LanguageUndetectedError
from app.core.security import InputLimits, RedactionResult, enforce_limits, redact_secrets

# Parse in a worker thread above this size so large snippets don't block the event loop.
PARSE_OFFLOAD_BYTES = 4_096


@dataclass(frozen=True, slots=True)
class PreparedSnippet:
    """Redacted code with its language and analysis. Raw user code never leaves `prepare`."""

    code: str
    language: Language
    detected: bool
    analysis: CodeAnalysis
    redaction_count: int


class AnalyzeService:
    """Validates, redacts and analyses submitted code. Never executes it."""

    def __init__(self, limits: InputLimits) -> None:
        self._limits = limits

    async def prepare(self, code: str, language: Language | None) -> PreparedSnippet:
        """Run the preprocessing pipeline. Raises `InputTooLargeError` or
        `LanguageUndetectedError`; syntax errors are returned inside the analysis.
        """
        enforce_limits(code, self._limits)
        redaction = redact_secrets(normalize_newlines(code))
        if len(code) > PARSE_OFFLOAD_BYTES:
            return await anyio.to_thread.run_sync(_prepare_redacted, redaction, language)
        return _prepare_redacted(redaction, language)


def _prepare_redacted(redaction: RedactionResult, language: Language | None) -> PreparedSnippet:
    detected = language is None
    chosen = language or detect_language(redaction.text).language
    if chosen is None:
        raise LanguageUndetectedError(
            "Could not tell whether this is Python or JavaScript. Choose a language."
        )
    return PreparedSnippet(
        code=redaction.text,
        language=chosen,
        detected=detected,
        analysis=analyzer_for(chosen).analyze(redaction.text),
        redaction_count=redaction.count,
    )
