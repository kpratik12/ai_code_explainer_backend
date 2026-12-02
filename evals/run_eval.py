"""Eval runner: scores a Groq model on the shared eval cases.

Usage (from backend/):
    uv run python -m evals.run_eval                          # AST fact check only, no LLM
    uv run python -m evals.run_eval --live [--model <id>] [--prompt explain.v1] [--write-score]
    uv run python -m evals.run_eval --recording <file.json>  # replay a FakeProvider recording

Every run first checks each case in `evals/cases/*.json` against the real analyzer and
stops if any fact is wrong. `--live` then runs each case, one at a time, through the real
pipeline (preprocess → analyzer → prompt builder → GroqProvider → validator, with
production's single repair call), using GROQ_API_KEY from the environment. It honours
Groq's rate-limit headers and `retry-after`, and writes
`evals/reports/<model>__<prompt>__<date>.json`.

`--write-score` sets `eval_grounding` for the model in `config/models.yaml`, only after a
live run of the full case set that completed with no errors.
"""

import argparse
import asyncio
from collections.abc import Sequence
from contextlib import AsyncExitStack
from pathlib import Path

import structlog

from app.core.clock import Clock, SystemClock
from app.core.config import Settings, get_settings
from app.core.logging import configure_logging
from app.core.security import InputLimits
from app.llm.adapters.fake import FakeProvider
from app.llm.adapters.groq import GroqProvider, create_groq_client
from app.llm.models import ModelRegistryError, load_models_config, write_eval_grounding
from app.llm.provider import LLMProvider, ModelSpec
from evals.cases import CASES_DIR, EvalCase, EvalCaseError, fact_failures, load_cases, prepare_case
from evals.pacing import MAX_WAIT_S, PacedCaller, PacingPolicy, Sleep
from evals.report import REPORTS_DIR, EvalReport, ReportSource, write_report
from evals.suite import SuiteConfig, run_suite

log = structlog.get_logger(__name__)

EXIT_OK = 0
EXIT_FACTS_FAILED = 1
EXIT_USAGE = 2
EXIT_RUN_INCOMPLETE = 3


def build_parser(settings: Settings) -> argparse.ArgumentParser:
    """Command-line options (defaults come from `Settings`)."""
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--live", action="store_true", help="Call Groq for every case.")
    mode.add_argument("--recording", type=Path, help="Replay a FakeProvider recording.")
    parser.add_argument("--model", help="Model ID from models.yaml (default: its default).")
    parser.add_argument("--prompt", default=settings.prompt_explain_version)
    parser.add_argument("--write-score", action="store_true", help="Update eval_grounding.")
    parser.add_argument("--cases", type=Path, default=CASES_DIR)
    parser.add_argument("--reports-dir", type=Path, default=REPORTS_DIR)
    parser.add_argument("--models-config", type=Path, default=settings.models_config_path)
    parser.add_argument("--max-wait-s", type=float, default=MAX_WAIT_S)
    return parser


async def check_facts(cases: Sequence[EvalCase], limits: InputLimits) -> dict[str, list[str]]:
    """Analyzer facts that do not match, by case ID (empty when everything matches)."""
    failures: dict[str, list[str]] = {}
    for case in cases:
        prepared = await prepare_case(case, limits)
        problems = fact_failures(case, prepared.analysis)
        if problems:
            failures[case.id] = problems
    return failures


def _usage_error(args: argparse.Namespace) -> str | None:
    if args.write_score and not args.live:
        return "--write-score needs --live"
    if args.write_score and args.cases.resolve() != CASES_DIR.resolve():
        return "--write-score needs the full case set (do not pass --cases)"
    return None


async def run(
    args: argparse.Namespace,
    settings: Settings,
    *,
    provider: LLMProvider | None = None,
    sleep: Sleep = asyncio.sleep,
    clock: Clock | None = None,
) -> int:
    """Run the eval described by `args`. `provider` replaces Groq (tests only)."""
    usage = _usage_error(args)
    if usage is not None:
        log.error("eval.usage", detail=usage)
        return EXIT_USAGE
    limits = InputLimits(max_bytes=settings.max_code_bytes, max_lines=settings.max_code_lines)
    try:
        cases = load_cases(args.cases)
    except EvalCaseError as exc:
        log.error("eval.bad_case", detail=str(exc))
        return EXIT_FACTS_FAILED
    failures = await check_facts(cases, limits)
    log.info("eval.facts", cases=len(cases), failed=failures)
    if failures:
        return EXIT_FACTS_FAILED
    if not args.live and args.recording is None:
        return EXIT_OK
    try:
        spec = _model_spec(args.models_config, args.model)
    except ModelRegistryError as exc:
        log.error("eval.unknown_model", detail=str(exc))
        return EXIT_USAGE
    source: ReportSource = "live" if args.live else "recording"
    config = SuiteConfig(
        model=spec,
        prompt_version=args.prompt,
        temperature=settings.llm_temperature,
        max_tokens=settings.llm_max_tokens,
        limits=limits,
        source=source,
    )
    policy = PacingPolicy(
        max_retries=settings.llm_max_retries,
        backoff_base_s=settings.llm_backoff_base_s,
        max_wait_s=args.max_wait_s,
    )
    async with AsyncExitStack() as stack:
        chosen = provider or await _provider(args, settings, stack)
        if chosen is None:
            log.error("eval.no_api_key", detail="set GROQ_API_KEY for --live")
            return EXIT_USAGE
        report = await run_suite(
            cases, PacedCaller(chosen, policy, sleep), config, clock or SystemClock()
        )
    return _finish(args, report)


def _model_spec(models_config: Path, model_id: str | None) -> ModelSpec:
    """The model to score: any entry in models.yaml, enabled or not (eval comes first)."""
    config = load_models_config(models_config)
    wanted = model_id or config.default
    for entry in config.models:
        if entry.id == wanted:
            return ModelSpec(id=entry.id, max_output_tokens=entry.max_output_tokens)
    raise ModelRegistryError(f"Model {wanted!r} is not in {models_config.name}")


async def _provider(
    args: argparse.Namespace, settings: Settings, stack: AsyncExitStack
) -> LLMProvider | None:
    if args.recording is not None:
        return FakeProvider.from_recording(args.recording)
    if settings.groq_api_key is None:
        return None
    client = create_groq_client(settings.groq_api_key, settings.llm_timeout_s)
    stack.push_async_callback(client.close)
    return GroqProvider(client)


def _finish(args: argparse.Namespace, report: EvalReport) -> int:
    totals = report.totals
    log.info(
        "eval.totals",
        model=report.model,
        prompt=report.prompt_version,
        completed=report.completed,
        **totals.model_dump(),
    )
    if report.source == "live":
        log.info("eval.report_written", path=str(write_report(report, args.reports_dir)))
    if not report.completed:
        if args.write_score:
            log.error("eval.score_not_written", reason="the run had errors or stopped early")
        return EXIT_RUN_INCOMPLETE
    if args.write_score:
        write_eval_grounding(args.models_config, report.model, totals.grounding_rate)
        log.info("eval.score_written", model=report.model, eval_grounding=totals.grounding_rate)
    return EXIT_OK


def main(argv: Sequence[str] | None = None) -> int:
    """Parse arguments, configure logging and run the eval."""
    settings = get_settings()
    args = build_parser(settings).parse_args(argv)
    configure_logging(settings)
    return asyncio.run(run(args, settings))


if __name__ == "__main__":
    raise SystemExit(main())
