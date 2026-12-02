"""Eval report: per-case results, totals and the JSON file written per run."""

import re
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict

from evals.cases import EVALS_ROOT

REPORTS_DIR = EVALS_ROOT / "reports"
_UNSAFE_FILENAME_CHARS = re.compile(r"[^A-Za-z0-9._-]+")

# ok: valid first time · repaired: valid after the repair call · low_confidence: invalid twice,
# sanitized like production · invalid_output: nothing usable · syntax_rejected: the pipeline
# refused the code before any LLM call (expected for syntax_error cases) · error: provider error.
CaseOutcome = Literal[
    "ok", "repaired", "low_confidence", "invalid_output", "syntax_rejected", "error"
]
ReportSource = Literal["live", "recording"]


class CaseResult(BaseModel):
    """One case. Score fields are None when the case made no LLM call or failed."""

    model_config = ConfigDict(extra="forbid")

    id: str
    language: str
    tags: list[str]
    outcome: CaseOutcome
    grounded: bool | None
    first_try_errors: list[str]
    must_mention_recall: float | None
    must_mention_found: list[str]
    must_mention_missed: list[str]
    must_not_mention_violations: list[str]
    segment_accuracy: float | None
    segments_cited: list[str]
    segments_missed: list[str]
    llm_calls: int
    input_tokens: int
    output_tokens: int
    latency_ms: int
    error: str | None


class Totals(BaseModel):
    """Run-level scores.

    `grounding_rate` = grounded / llm_cases (errored cases count as not grounded).
    Recall and segment accuracy are pooled over every fact / expected segment of the
    cases that returned a result. `must_not_mention_violations` is a count of traps hit.
    """

    model_config = ConfigDict(extra="forbid")

    cases: int
    llm_cases: int
    syntax_rejected: int
    errors: int
    grounded: int
    grounding_rate: float
    must_mention_recall: float
    must_not_mention_violations: int
    cases_with_violations: int
    segment_accuracy: float
    input_tokens: int
    output_tokens: int


class EvalReport(BaseModel):
    """Everything one run produced. `completed` is False if any case errored or was skipped."""

    model_config = ConfigDict(extra="forbid")

    model: str
    prompt_version: str
    source: ReportSource
    temperature: float
    max_tokens: int
    started_at: datetime
    finished_at: datetime
    completed: bool
    aborted_reason: str | None
    totals: Totals
    cases: list[CaseResult]


def _share(part: float, whole: float) -> float:
    return part / whole if whole else 0.0


def compute_totals(results: Sequence[CaseResult]) -> Totals:
    """Aggregate per-case results into run-level scores."""
    llm_results = [result for result in results if result.outcome != "syntax_rejected"]
    grounded = sum(1 for result in llm_results if result.grounded)
    found = sum(len(result.must_mention_found) for result in llm_results)
    missed = sum(len(result.must_mention_missed) for result in llm_results)
    cited = sum(len(result.segments_cited) for result in llm_results)
    uncited = sum(len(result.segments_missed) for result in llm_results)
    return Totals(
        cases=len(results),
        llm_cases=len(llm_results),
        syntax_rejected=len(results) - len(llm_results),
        errors=sum(1 for result in results if result.outcome == "error"),
        grounded=grounded,
        grounding_rate=_share(grounded, len(llm_results)),
        must_mention_recall=_share(found, found + missed),
        must_not_mention_violations=sum(len(r.must_not_mention_violations) for r in results),
        cases_with_violations=sum(1 for r in results if r.must_not_mention_violations),
        segment_accuracy=_share(cited, cited + uncited),
        input_tokens=sum(result.input_tokens for result in results),
        output_tokens=sum(result.output_tokens for result in results),
    )


def report_path(directory: Path, model: str, prompt_version: str, run_date: datetime) -> Path:
    """`<dir>/<model>__<prompt>__<YYYY-MM-DD>.json`, with `/` and other unsafe chars as `-`."""
    safe_model = _UNSAFE_FILENAME_CHARS.sub("-", model)
    safe_prompt = _UNSAFE_FILENAME_CHARS.sub("-", prompt_version)
    return directory / f"{safe_model}__{safe_prompt}__{run_date.date().isoformat()}.json"


def write_report(report: EvalReport, directory: Path) -> Path:
    """Write `report` as indented JSON and return its path (same-day runs overwrite)."""
    directory.mkdir(parents=True, exist_ok=True)
    path = report_path(directory, report.model, report.prompt_version, report.started_at)
    path.write_text(report.model_dump_json(indent=2) + "\n", encoding="utf-8")
    return path
