"""Eval case format (`backend/evals/cases/*.json`) and the offline AST fact check.

`backend/evals/expected.schema.json` is generated from `EvalCase`; regenerate it with
`uv run python -m evals.cases` after changing these models.
"""

import json
from pathlib import Path
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.analysis.base import CodeAnalysis, SegmentKind
from app.core.config import BACKEND_ROOT
from app.core.security import InputLimits
from app.services.analyze import AnalyzeService, PreparedSnippet

EVALS_ROOT = BACKEND_ROOT / "evals"
CASES_DIR = EVALS_ROOT / "cases"
SCHEMA_PATH = EVALS_ROOT / "expected.schema.json"
JSON_SCHEMA_DIALECT = "https://json-schema.org/draft/2020-12/schema"


class EvalCaseError(Exception):
    """A case file is malformed or does not match its file name."""


class Fact(BaseModel):
    """Something a correct explanation must say. Matches if any phrase appears."""

    model_config = ConfigDict(extra="forbid")

    fact: str = Field(min_length=1, description="What the explanation must convey.")
    any_of: list[str] = Field(
        min_length=1,
        description="Phrases; case-insensitive substring match on the sentence text "
        "with backticks removed.",
    )


class Trap(BaseModel):
    """Something a correct explanation must not say. Violated if any phrase appears."""

    model_config = ConfigDict(extra="forbid")

    trap: str = Field(min_length=1, description="The wrong claim this guards against.")
    any_of: list[str] = Field(min_length=1, description="Phrases, matched like `Fact.any_of`.")


class ExpectedSegment(BaseModel):
    """A key segment, copied from the analyzer output, that a good answer should cite."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=r"^seg_[1-9][0-9]*$")
    kind: SegmentKind
    name: str | None


class ExpectedFacts(BaseModel):
    """What the analyzer must produce and what the explanation must (not) say."""

    model_config = ConfigDict(extra="forbid")

    syntax_error: bool = Field(
        default=False,
        description="True if the code must fail to parse; the pipeline then rejects it "
        "before any LLM call, so the lists below must be empty.",
    )
    segment_kinds: list[SegmentKind] = Field(
        description="Every segment kind the analyzer emits, in order (regression check)."
    )
    expected_segments: list[ExpectedSegment]
    must_mention: list[Fact]
    must_not_mention: list[Trap]

    @model_validator(mode="after")
    def _check_shape(self) -> Self:
        lists = (self.segment_kinds, self.expected_segments, self.must_mention)
        if self.syntax_error and (any(lists) or self.must_not_mention):
            raise ValueError("syntax_error cases must not list segments or facts")
        if not self.syntax_error and not all((*lists, self.must_not_mention)):
            raise ValueError(
                "cases need segment_kinds, expected_segments, must_mention and must_not_mention"
            )
        return self


class EvalCase(BaseModel):
    """One eval snippet. Its file must be named `<id>.json`."""

    model_config = ConfigDict(extra="forbid", title="Eval case")

    id: str = Field(pattern=r"^[a-z0-9_]+$")
    language: Literal["python", "javascript"]
    description: str = Field(min_length=1)
    tags: list[str] = Field(min_length=1)
    code: str = Field(min_length=1)
    expected: ExpectedFacts


def load_cases(directory: Path = CASES_DIR) -> list[EvalCase]:
    """All cases in `directory`, sorted by file name. Raises `EvalCaseError`."""
    cases = []
    for path in sorted(directory.glob("*.json")):
        try:
            case = EvalCase.model_validate_json(path.read_text(encoding="utf-8"))
        except ValueError as exc:
            raise EvalCaseError(f"{path.name}: {exc}") from exc
        if case.id != path.stem:
            raise EvalCaseError(f"{path.name}: id {case.id!r} must match the file name")
        cases.append(case)
    return cases


async def prepare_case(case: EvalCase, limits: InputLimits) -> PreparedSnippet:
    """Run the production preprocessing (limits, redaction, analysis) on a case."""
    return await AnalyzeService(limits).prepare(case.code, case.language)


def fact_failures(case: EvalCase, analysis: CodeAnalysis) -> list[str]:
    """How the analysis differs from what the case expects (empty if it matches)."""
    expected = case.expected
    failures: list[str] = []
    if expected.syntax_error == analysis.is_valid:
        failures.append(f"syntax_error is {expected.syntax_error}, analyzer disagrees")
    kinds = [segment.kind for segment in analysis.segments]
    if kinds != expected.segment_kinds:
        failures.append(f"segment kinds {kinds} != {expected.segment_kinds}")
    segments = {segment.id: segment for segment in analysis.segments}
    for wanted in expected.expected_segments:
        actual = segments.get(wanted.id)
        if actual is None or (actual.kind, actual.name) != (wanted.kind, wanted.name):
            failures.append(f"expected segment {wanted.id} ({wanted.kind}, {wanted.name!r})")
    return failures


def case_json_schema() -> dict[str, object]:
    """The JSON schema of a case file (`backend/evals/expected.schema.json`)."""
    schema = EvalCase.model_json_schema()
    return {"$schema": JSON_SCHEMA_DIALECT, **schema}


def render_case_schema() -> str:
    """`case_json_schema()` as the exact text stored in `SCHEMA_PATH`."""
    return json.dumps(case_json_schema(), indent=2) + "\n"


if __name__ == "__main__":
    SCHEMA_PATH.write_text(render_case_schema(), encoding="utf-8")
