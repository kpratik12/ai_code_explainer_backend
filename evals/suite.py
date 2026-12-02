"""Runs eval cases through the real pipeline: preprocess → analyzer → prompt builder →
provider → validator (with production's single repair call) → scoring.

The provider is any `LLMProvider`: `GroqProvider` for `--live`, `FakeProvider` for
recordings and tests. Nothing here logs code, prompts or completions.
"""

from collections.abc import Sequence
from dataclasses import dataclass

import structlog

from app.analysis.base import CodeAnalysis
from app.core.clock import Clock
from app.core.errors import ModelUnavailableError, UpstreamLLMError
from app.core.security import InputLimits
from app.llm.prompt_builder import Prompt, build_explain_prompt, build_repair_prompt
from app.llm.provider import ModelSpec, StructuredResult
from app.llm.schemas import ExplanationOutput
from app.llm.validator import sanitize_explanation, validate_explanation
from evals.cases import EvalCase, prepare_case
from evals.pacing import EvalAbortedError, PacedCaller
from evals.report import CaseOutcome, CaseResult, EvalReport, ReportSource, compute_totals
from evals.scoring import score_content

log = structlog.get_logger(__name__)

# No explanation to score: the pipeline refused the code, or the provider failed.
_UNSCORED_OUTCOMES: frozenset[CaseOutcome] = frozenset({"syntax_rejected", "error"})


@dataclass(frozen=True, slots=True)
class SuiteConfig:
    """What to run: the model and the production generation settings."""

    model: ModelSpec
    prompt_version: str
    temperature: float
    max_tokens: int
    limits: InputLimits
    source: ReportSource


@dataclass(frozen=True, slots=True)
class _Generation:
    outcome: CaseOutcome
    output: ExplanationOutput | None
    first_try_errors: tuple[str, ...]
    calls: tuple[StructuredResult, ...]


class _CaseFailedError(Exception):
    def __init__(self, error: UpstreamLLMError, calls: Sequence[StructuredResult]) -> None:
        super().__init__(str(error))
        self.error = error
        self.calls = tuple(calls)


async def run_suite(
    cases: Sequence[EvalCase], caller: PacedCaller, config: SuiteConfig, clock: Clock
) -> EvalReport:
    """Run every case in order, one at a time, and build the report.

    Stops early (`completed=False`) if the model is unavailable or rate limits make
    waiting impractical.
    """
    started_at = clock.now()
    results: list[CaseResult] = []
    aborted: str | None = None
    for case in cases:
        try:
            result = await run_case(case, caller, config)
        except (ModelUnavailableError, EvalAbortedError) as exc:
            aborted = f"{case.id}: {exc}"
            log.warning("eval.aborted", case=case.id, reason=type(exc).__name__)
            break
        results.append(result)
        _log_case(result)
    totals = compute_totals(results)
    return EvalReport(
        model=config.model.id,
        prompt_version=config.prompt_version,
        source=config.source,
        temperature=config.temperature,
        max_tokens=config.max_tokens,
        started_at=started_at,
        finished_at=clock.now(),
        completed=aborted is None and totals.errors == 0 and len(results) == len(cases),
        aborted_reason=aborted,
        totals=totals,
        cases=results,
    )


async def run_case(case: EvalCase, caller: PacedCaller, config: SuiteConfig) -> CaseResult:
    """Explain and score one case. Provider errors become an `error` outcome."""
    prepared = await prepare_case(case, config.limits)
    if not prepared.analysis.is_valid:
        return _result(case, _Generation("syntax_rejected", None, (), ()))
    try:
        generation = await _generate(prepared.code, prepared.analysis, caller, config)
    except _CaseFailedError as failure:
        return _error_result(case, failure)
    return _result(case, generation)


async def _generate(
    code: str, analysis: CodeAnalysis, caller: PacedCaller, config: SuiteConfig
) -> _Generation:
    prompt = build_explain_prompt(config.prompt_version, code, analysis)
    calls: list[StructuredResult] = []
    first = await _call(caller, prompt, config, calls)
    report = validate_explanation(first.content, analysis)
    if report.ok:
        return _Generation("ok", report.output, (), tuple(calls))
    repair = build_repair_prompt(prompt, first.content, report.errors)
    second = validate_explanation((await _call(caller, repair, config, calls)).content, analysis)
    if second.ok:
        return _Generation("repaired", second.output, report.errors, tuple(calls))
    best = second.output or report.output
    sanitized = sanitize_explanation(best, analysis) if best is not None else None
    if sanitized is None or not sanitized.sentences:
        return _Generation("invalid_output", None, report.errors, tuple(calls))
    return _Generation("low_confidence", sanitized, report.errors, tuple(calls))


async def _call(
    caller: PacedCaller,
    prompt: Prompt,
    config: SuiteConfig,
    calls: list[StructuredResult],
) -> StructuredResult:
    try:
        result = await caller.complete(
            prompt, config.model, max_tokens=config.max_tokens, temperature=config.temperature
        )
    except ModelUnavailableError:
        raise
    except UpstreamLLMError as exc:
        raise _CaseFailedError(exc, calls) from exc
    calls.append(result)
    return result


def _result(case: EvalCase, generation: _Generation) -> CaseResult:
    calls = generation.calls
    rejected = generation.outcome == "syntax_rejected"
    scored = generation.outcome not in _UNSCORED_OUTCOMES
    score = score_content(case.expected, generation.output) if scored else None
    return CaseResult(
        id=case.id,
        language=case.language,
        tags=case.tags,
        outcome=generation.outcome,
        grounded=None if rejected else generation.outcome == "ok",
        first_try_errors=list(generation.first_try_errors),
        must_mention_recall=score.must_mention_recall if score else None,
        must_mention_found=list(score.mentioned) if score else [],
        must_mention_missed=list(score.missed) if score else [],
        must_not_mention_violations=list(score.violations) if score else [],
        segment_accuracy=score.segment_accuracy if score else None,
        segments_cited=list(score.segments_cited) if score else [],
        segments_missed=list(score.segments_missed) if score else [],
        llm_calls=len(calls),
        input_tokens=sum(call.input_tokens for call in calls),
        output_tokens=sum(call.output_tokens for call in calls),
        latency_ms=sum(call.latency_ms for call in calls),
        error=None,
    )


def _error_result(case: EvalCase, failure: _CaseFailedError) -> CaseResult:
    result = _result(case, _Generation("error", None, (), failure.calls))
    return result.model_copy(update={"error": f"{failure.error.type_slug}: {failure.error.detail}"})


def _log_case(result: CaseResult) -> None:
    log.info(
        "eval.case",
        case=result.id,
        outcome=result.outcome,
        grounded=result.grounded,
        must_mention_recall=result.must_mention_recall,
        violations=len(result.must_not_mention_violations),
        segment_accuracy=result.segment_accuracy,
        llm_calls=result.llm_calls,
        input_tokens=result.input_tokens,
        output_tokens=result.output_tokens,
    )
