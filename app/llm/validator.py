"""Validates LLM output against the AST. Every LLM answer passes through here first.

Checks: the schema; 2 to 4 sentences; every `segment_id` exists in the `CodeAnalysis`; every
identifier is a symbol, call, name or language builtin; no line-number references.

Optimizations: the schema; the optimized code is within the size limits, parses in the same
language and still defines every function and class; the listed changes only mention
identifiers from either version and match whether the code changed at all.
"""

import re
from dataclasses import dataclass

import pydantic

from app.analysis import analyzer_for
from app.analysis.base import CodeAnalysis, count_lines
from app.analysis.vocabulary import language_vocabulary
from app.llm.schemas import ExplanationOutput, OptimizationOutput, SentenceOutput

MIN_SENTENCES = 2
MAX_SENTENCES = 4
MAX_SENTENCE_CHARS = 400
MAX_ASSUMPTIONS = 5
MAX_ASSUMPTION_CHARS = 300
MAX_CHANGES = 5
MAX_CHANGE_CHARS = 300
# Names callers depend on: an optimized version must keep defining all of them.
KEPT_DEFINITION_KINDS = frozenset({"function", "class"})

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


@dataclass(frozen=True, slots=True)
class CodeLimits:
    """Size limits for generated code (the same limits as submitted code)."""

    max_bytes: int
    max_lines: int


@dataclass(frozen=True, slots=True)
class OptimizationReport:
    """Optimization validator outcome. `output` is None when the content is not schema-valid."""

    output: OptimizationOutput | None
    errors: tuple[str, ...]

    @property
    def ok(self) -> bool:
        """Whether the output passed every check."""
        return self.output is not None and not self.errors


def validate_optimization(
    content: str, code: str, analysis: CodeAnalysis, limits: CodeLimits
) -> OptimizationReport:
    """Parse `content` and check the optimized code against the original `code` and `analysis`.

    The optimized code is only parsed into an AST, never executed.
    """
    try:
        output = OptimizationOutput.model_validate_json(content)
    except pydantic.ValidationError as exc:
        return OptimizationReport(
            output=None,
            errors=(f"Output does not match the JSON schema ({exc.error_count()} errors).",),
        )
    error, optimized = _analyze_optimized_code(output.optimized_code, analysis, limits)
    if error is not None or optimized is None:
        return OptimizationReport(output=output, errors=(error or "optimized_code is invalid.",))
    allowed = allowed_identifiers(analysis) | allowed_identifiers(optimized)
    changed = _normalized(output.optimized_code) != _normalized(code)
    errors = _check_changes(output, allowed, code_changed=changed)
    return OptimizationReport(output=output, errors=tuple(errors))


def _analyze_optimized_code(
    code: str, original: CodeAnalysis, limits: CodeLimits
) -> tuple[str | None, CodeAnalysis | None]:
    """Return (error, None) for unusable code, or (None, analysis of the optimized code)."""
    if not code.strip():
        return "optimized_code is empty.", None
    if len(code.encode("utf-8")) > limits.max_bytes or count_lines(code) > limits.max_lines:
        limit = f"{limits.max_lines} lines or {limits.max_bytes} bytes"
        return f"optimized_code is longer than {limit}.", None
    optimized = analyzer_for(original.language).analyze(code)
    if not optimized.is_valid:
        return f"optimized_code is not valid {original.language}: it has syntax errors.", None
    missing = sorted(_kept_definitions(original) - _kept_definitions(optimized))
    if missing:
        return f"optimized_code no longer defines {', '.join(missing)}; keep every name.", None
    return None, optimized


def _kept_definitions(analysis: CodeAnalysis) -> frozenset[str]:
    return frozenset(
        symbol.name
        for symbol in analysis.symbols.definitions
        if symbol.kind in KEPT_DEFINITION_KINDS
    )


def _normalized(code: str) -> str:
    return "\n".join(line.rstrip() for line in code.strip().splitlines())


def _check_changes(
    output: OptimizationOutput, allowed: frozenset[str], *, code_changed: bool
) -> list[str]:
    errors: list[str] = []
    if len(output.changes) > MAX_CHANGES:
        errors.append(f"List at most {MAX_CHANGES} changes.")
    if len(output.assumptions) > MAX_ASSUMPTIONS:
        errors.append(f"List at most {MAX_ASSUMPTIONS} assumptions.")
    if code_changed and not output.changes:
        errors.append("optimized_code differs from the code, so list what changed.")
    if not code_changed and output.changes:
        errors.append("optimized_code is identical to the code, so changes must be empty.")
    for number, change in enumerate(output.changes, start=1):
        errors.extend(_check_change(number, change, allowed))
    return errors


def _check_change(number: int, change: str, allowed: frozenset[str]) -> list[str]:
    errors: list[str] = []
    prefix = f"Change {number}"
    text = change.strip()
    if not text:
        errors.append(f"{prefix} is empty.")
    if len(text) > MAX_CHANGE_CHARS:
        errors.append(f"{prefix} is longer than {MAX_CHANGE_CHARS} characters.")
    if _LINE_REFERENCE.search(text):
        errors.append(f"{prefix} mentions a line number.")
    for identifier in mentioned_identifiers(text):
        if identifier not in allowed:
            errors.append(f"{prefix} mentions {identifier!r}, which is not in either version.")
    return errors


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
