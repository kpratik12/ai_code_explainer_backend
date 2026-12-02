"""Validates LLM output against the AST. Every LLM answer passes through here first.

Checks: the schema; 2 to 4 sentences; every `segment_id` exists in the `CodeAnalysis`; every
identifier is a symbol, call, name or language builtin; no line-number references.
"""

import re
from dataclasses import dataclass

import pydantic

from app.analysis.base import CodeAnalysis
from app.analysis.vocabulary import language_vocabulary
from app.llm.schemas import ExplanationOutput, SentenceOutput

MIN_SENTENCES = 2
MAX_SENTENCES = 4
MAX_SENTENCE_CHARS = 400
MAX_ASSUMPTIONS = 5
MAX_ASSUMPTION_CHARS = 300

_LINE_REFERENCE = re.compile(r"\b(?:lines?|ln)\s*#?\d+", re.IGNORECASE)
_INLINE_CODE = re.compile(r"`([^`\n]+)`")
_IDENTIFIER = re.compile(r"[A-Za-z_$][A-Za-z0-9_$]*")
_STRING_QUOTES = ("'", '"')


@dataclass(frozen=True, slots=True)
class ValidationReport:
    """Validator outcome. `output` is None when the content is not schema-valid JSON."""

    output: ExplanationOutput | None
    errors: tuple[str, ...]

    @property
    def ok(self) -> bool:
        """Whether the output passed every check."""
        return self.output is not None and not self.errors


def allowed_identifiers(analysis: CodeAnalysis) -> frozenset[str]:
    """Identifiers an explanation may mention: from the code or the language itself."""
    symbols = analysis.symbols
    names = set(symbols.names)
    names.update(symbol.name for symbol in symbols.definitions)
    for call in symbols.calls:
        names.add(call)
        names.update(call.split("."))
    return frozenset(names) | language_vocabulary(analysis.language)


def validate_explanation(content: str, analysis: CodeAnalysis) -> ValidationReport:
    """Parse `content` with the output model and check it against `analysis`."""
    try:
        output = ExplanationOutput.model_validate_json(content)
    except pydantic.ValidationError as exc:
        return ValidationReport(
            output=None,
            errors=(f"Output does not match the JSON schema ({exc.error_count()} errors).",),
        )
    return ValidationReport(output=output, errors=tuple(_check(output, analysis)))


def _check(output: ExplanationOutput, analysis: CodeAnalysis) -> list[str]:
    errors: list[str] = []
    count = len(output.sentences)
    if not MIN_SENTENCES <= count <= MAX_SENTENCES:
        errors.append(f"Write {MIN_SENTENCES}-{MAX_SENTENCES} sentences, not {count}.")
    if len(output.assumptions) > MAX_ASSUMPTIONS:
        errors.append(f"List at most {MAX_ASSUMPTIONS} assumptions.")
    segment_ids = analysis.segment_ids()
    allowed = allowed_identifiers(analysis)
    for number, sentence in enumerate(output.sentences, start=1):
        errors.extend(_check_sentence(number, sentence, segment_ids, allowed))
    return errors


def _check_sentence(
    number: int, sentence: SentenceOutput, segment_ids: frozenset[str], allowed: frozenset[str]
) -> list[str]:
    errors: list[str] = []
    prefix = f"Sentence {number}"
    text = sentence.text.strip()
    if not text:
        errors.append(f"{prefix} is empty.")
    if len(text) > MAX_SENTENCE_CHARS:
        errors.append(f"{prefix} is longer than {MAX_SENTENCE_CHARS} characters.")
    if _LINE_REFERENCE.search(text):
        errors.append(f"{prefix} mentions a line number; refer to segments instead.")
    if not sentence.segment_ids:
        errors.append(f"{prefix} has no segment_ids.")
    for segment_id in sentence.segment_ids:
        if segment_id not in segment_ids:
            errors.append(f"{prefix} uses unknown segment_id {segment_id!r}.")
    for identifier in [*sentence.identifiers, *mentioned_identifiers(text)]:
        if identifier not in allowed:
            errors.append(f"{prefix} mentions {identifier!r}, which is not in the code.")
    return errors


def mentioned_identifiers(text: str) -> list[str]:
    """Identifier tokens inside inline-code spans, skipping quoted string literals."""
    tokens: list[str] = []
    for span in _INLINE_CODE.findall(text):
        if span.strip().startswith(_STRING_QUOTES):
            continue
        tokens.extend(_IDENTIFIER.findall(span))
    return tokens


def sanitize_explanation(output: ExplanationOutput, analysis: CodeAnalysis) -> ExplanationOutput:
    """Best-effort cleanup after a failed repair: drop invalid anchors, force low confidence.

    Unknown segment IDs and identifiers are removed, empty sentences dropped, and the
    sentence and assumption counts and lengths are clipped.
    """
    segment_ids = analysis.segment_ids()
    allowed = allowed_identifiers(analysis)
    sentences = [
        SentenceOutput(
            text=sentence.text.strip()[:MAX_SENTENCE_CHARS],
            segment_ids=[sid for sid in sentence.segment_ids if sid in segment_ids],
            identifiers=[name for name in sentence.identifiers if name in allowed],
        )
        for sentence in output.sentences
        if sentence.text.strip()
    ][:MAX_SENTENCES]
    assumptions = [a.strip()[:MAX_ASSUMPTION_CHARS] for a in output.assumptions if a.strip()]
    return ExplanationOutput(
        sentences=sentences, confidence="low", assumptions=assumptions[:MAX_ASSUMPTIONS]
    )
