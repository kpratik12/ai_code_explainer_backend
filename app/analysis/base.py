"""Analysis result types and helpers shared by the language analyzers.

PURE module: no I/O, no DB, no network, no logging.

Ranges use 1-based lines and 0-based, end-exclusive character (code point) columns.
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict

Language = Literal["python", "javascript"]
SUPPORTED_LANGUAGES: tuple[Language, ...] = ("python", "javascript")

# `with` is Python-only: JavaScript's `with` statement is forbidden in strict mode and modules.
SegmentKind = Literal[
    "import",
    "function",
    "class",
    "method",
    "loop",
    "conditional",
    "try",
    "with",
    "assignment",
    "return",
    "call",
]
SymbolKind = Literal["function", "class", "variable", "parameter", "import"]

MAX_SEGMENTS = 200
MAX_SYNTAX_ERRORS = 20
MAX_NAME_LENGTH = 80


class Segment(BaseModel):
    """A highlightable code region. `id` is assigned by source position (`seg_1`, …)."""

    model_config = ConfigDict(frozen=True)

    id: str
    kind: SegmentKind
    name: str | None
    start_line: int
    start_col: int
    end_line: int
    end_col: int
    parent_id: str | None


class Symbol(BaseModel):
    """A name defined in the snippet."""

    model_config = ConfigDict(frozen=True)

    name: str
    kind: SymbolKind
    line: int


class SymbolTable(BaseModel):
    """Definitions, calls and every identifier that appears in the snippet."""

    model_config = ConfigDict(frozen=True)

    definitions: list[Symbol]
    calls: list[str]
    names: list[str]


class SyntaxIssue(BaseModel):
    """A parse error location."""

    model_config = ConfigDict(frozen=True)

    line: int
    col: int
    message: str


class CodeAnalysis(BaseModel):
    """Everything the explanation pipeline knows about a snippet, derived from its AST."""

    model_config = ConfigDict(frozen=True)

    language: Language
    line_count: int
    segments: list[Segment]
    symbols: SymbolTable
    syntax_errors: list[SyntaxIssue]
    truncated: bool

    @property
    def is_valid(self) -> bool:
        """Whether the code parsed without errors."""
        return not self.syntax_errors

    def segment_ids(self) -> frozenset[str]:
        """All segment IDs in this analysis."""
        return frozenset(segment.id for segment in self.segments)


class Analyzer(Protocol):
    """Turns source code into a `CodeAnalysis`. Must never raise on any input string."""

    language: Language

    def analyze(self, code: str) -> CodeAnalysis:
        """Analyze `code`."""
        ...


@dataclass(slots=True)
class SegmentDraft:
    """A segment before IDs are assigned. `parent` is the index of the parent draft."""

    kind: SegmentKind
    name: str | None
    start_line: int
    start_col: int
    end_line: int
    end_col: int
    parent: int | None


@dataclass(slots=True)
class AnalysisBuilder:
    """Collects drafts and symbols while walking a tree, then builds a `CodeAnalysis`."""

    language: Language
    drafts: list[SegmentDraft] = field(default_factory=list)
    definitions: list[Symbol] = field(default_factory=list)
    calls: set[str] = field(default_factory=set)
    names: set[str] = field(default_factory=set)

    def add_segment(self, draft: SegmentDraft) -> int:
        """Record a segment draft and return its index (used as a parent reference)."""
        self.drafts.append(draft)
        return len(self.drafts) - 1

    def define(self, name: str, kind: SymbolKind, line: int) -> None:
        """Record a definition (and its name)."""
        self.definitions.append(Symbol(name=name, kind=kind, line=line))
        self.names.add(name)

    def build(self, source: str) -> CodeAnalysis:
        """Assign positional IDs and return the final analysis."""
        segments, truncated = assign_segment_ids(self.drafts)
        unique_definitions = {(s.name, s.kind, s.line): s for s in self.definitions}
        return CodeAnalysis(
            language=self.language,
            line_count=count_lines(source),
            segments=segments,
            symbols=SymbolTable(
                definitions=sorted(unique_definitions.values(), key=lambda s: (s.line, s.name)),
                calls=sorted(self.calls),
                names=sorted(self.names),
            ),
            syntax_errors=[],
            truncated=truncated,
        )


def assign_segment_ids(drafts: Sequence[SegmentDraft]) -> tuple[list[Segment], bool]:
    """Sort drafts by position (outer before inner) and number them `seg_1`, `seg_2`, ….

    Keeps at most `MAX_SEGMENTS`; returns whether any were dropped.
    """
    order = sorted(
        range(len(drafts)),
        key=lambda i: (
            drafts[i].start_line,
            drafts[i].start_col,
            -drafts[i].end_line,
            -drafts[i].end_col,
        ),
    )
    kept = order[:MAX_SEGMENTS]
    ids = {draft_index: f"seg_{position}" for position, draft_index in enumerate(kept, start=1)}
    segments = [_to_segment(drafts[i], ids[i], ids) for i in kept]
    return segments, len(order) > MAX_SEGMENTS


def _to_segment(draft: SegmentDraft, segment_id: str, ids: dict[int, str]) -> Segment:
    return Segment(
        id=segment_id,
        kind=draft.kind,
        name=draft.name,
        start_line=draft.start_line,
        start_col=draft.start_col,
        end_line=draft.end_line,
        end_col=draft.end_col,
        parent_id=ids.get(draft.parent) if draft.parent is not None else None,
    )


def normalize_newlines(code: str) -> str:
    """Convert CRLF and CR line endings to LF."""
    return code.replace("\r\n", "\n").replace("\r", "\n")


def count_lines(source: str) -> int:
    """Number of lines as an editor shows them (a trailing newline adds no line)."""
    return len(source.splitlines())


def failed_analysis(language: Language, source: str, issues: Iterable[SyntaxIssue]) -> CodeAnalysis:
    """An analysis for code that did not parse: no segments, only the errors."""
    return CodeAnalysis(
        language=language,
        line_count=count_lines(source),
        segments=[],
        symbols=SymbolTable(definitions=[], calls=[], names=[]),
        syntax_errors=list(issues)[:MAX_SYNTAX_ERRORS],
        truncated=False,
    )


def clip_name(name: str | None) -> str | None:
    """Bound a segment or call name so pathological code can't bloat the prompt."""
    if name is None:
        return None
    return name if len(name) <= MAX_NAME_LENGTH else name[:MAX_NAME_LENGTH]


class ByteColumnMapper:
    """Converts UTF-8 byte columns (what parsers report) into character columns."""

    def __init__(self, source: str) -> None:
        self._lines = [line.encode("utf-8", "replace") for line in source.split("\n")]

    def char_col(self, line_index: int, byte_col: int) -> int:
        """Character column for a 0-based line index and UTF-8 byte offset."""
        if line_index < 0 or line_index >= len(self._lines):
            return byte_col
        return len(self._lines[line_index][:byte_col].decode("utf-8", "replace"))
