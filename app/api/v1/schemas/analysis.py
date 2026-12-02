"""Analysis-related API schemas (segments, symbols) and POST /analyze."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.services.analyze import PreparedSnippet

LanguageName = Literal["python", "javascript"]
SegmentKindName = Literal[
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
SymbolKindName = Literal["function", "class", "variable", "parameter", "import"]

# Code must not be whitespace-stripped: leading lines and indentation define the ranges.
CodeText = Annotated[str, StringConstraints(strip_whitespace=False, min_length=1)]


class SegmentSchema(BaseModel):
    """A highlightable range: 1-based lines, 0-based end-exclusive character columns."""

    id: str
    kind: SegmentKindName
    name: str | None
    start_line: int
    start_col: int
    end_line: int
    end_col: int
    parent_id: str | None


class SymbolSchema(BaseModel):
    """A name defined in the code."""

    name: str
    kind: SymbolKindName
    line: int


class SymbolsSchema(BaseModel):
    """Definitions, calls and all identifiers in the code."""

    definitions: list[SymbolSchema]
    calls: list[str]
    names: list[str]


class SyntaxErrorSchema(BaseModel):
    """A parse error location (1-based line, 0-based column)."""

    line: int
    col: int
    message: str


class AnalyzeRequest(BaseModel):
    """Code to analyse without calling the LLM."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    code: CodeText
    language: LanguageName | None = None


class AnalyzeResponse(BaseModel):
    """AST analysis of the (redacted) code."""

    language: LanguageName
    detected: bool = Field(description="True if the language was auto-detected.")
    line_count: int
    segments: list[SegmentSchema]
    symbols: SymbolsSchema
    syntax_errors: list[SyntaxErrorSchema]
    truncated: bool
    redactions: int

    @classmethod
    def from_prepared(cls, prepared: PreparedSnippet) -> "AnalyzeResponse":
        """Map a prepared snippet to the API contract."""
        analysis = prepared.analysis
        return cls(
            language=prepared.language,
            detected=prepared.detected,
            line_count=analysis.line_count,
            segments=[SegmentSchema.model_validate(s.model_dump()) for s in analysis.segments],
            symbols=SymbolsSchema.model_validate(analysis.symbols.model_dump()),
            syntax_errors=[
                SyntaxErrorSchema.model_validate(e.model_dump()) for e in analysis.syntax_errors
            ],
            truncated=analysis.truncated,
            redactions=prepared.redaction_count,
        )
