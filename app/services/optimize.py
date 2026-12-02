"""Optimize use case: stored (redacted) code → cache → prompt → LLM → validate → response.

Suggestions are not persisted; validated answers are kept in the in-process cache only
(ADR 0003). An LLM failure never fails the request: it returns `status="degraded"` with no
optimized code.
"""

from dataclasses import dataclass

import structlog

from app.analysis.base import Language
from app.cache.keys import build_cache_key
from app.cache.memory import MemoryCache
from app.core.errors import (
    ModelRateLimitedError,
    NoModelAvailableError,
    NotFoundError,
    UpstreamLLMError,
)
from app.db.repositories.explanations import ExplanationRepository
from app.db.session import Database
from app.llm.models import ModelRegistry
from app.llm.prompt_builder import Prompt, build_optimize_prompt, build_repair_prompt
from app.llm.provider import ModelSpec
from app.llm.schemas import OPTIMIZATION_SCHEMA, Confidence, OptimizationOutput
from app.llm.validator import CodeLimits, OptimizationReport, validate_optimization
from app.services.llm_runner import LLMCallOutcome, LLMRequest, LLMRunner
from app.services.results import (
    DegradedReason,
    ExplanationMeta,
    ExplanationResult,
    ExplanationStatus,
    result_from_rows,
)

log = structlog.get_logger(__name__)


@dataclass(frozen=True, slots=True)
class OptimizeCommand:
    """A request for an optimized version of an explained snippet."""

    explanation_id: str
    model: str | None


@dataclass(frozen=True, slots=True)
class CachedOptimization:
    """A validated suggestion reusable for identical code, language, model and prompt."""

    output: OptimizationOutput
    model: str


@dataclass(frozen=True, slots=True)
class OptimizeSettings:
    """Tunables for the optimize use case."""

    prompt_version: str
    temperature: float
    max_tokens: int
    limits: CodeLimits


@dataclass(frozen=True, slots=True)
class OptimizationResult:
    """A suggestion as returned to the API layer. `optimized_code` is None when degraded."""

    explanation_id: str
    status: ExplanationStatus
    degraded_reason: DegradedReason | None
    language: Language
    original_code: str
    optimized_code: str | None
    changes: tuple[str, ...]
    confidence: Confidence | None
    assumptions: tuple[str, ...]
    meta: ExplanationMeta
    redaction_count: int


@dataclass(frozen=True, slots=True)
class _Outcome:
    output: OptimizationOutput | None
    model: str | None
    fallback_used: bool
    cached: bool = False
    degraded_reason: DegradedReason | None = None

    @classmethod
    def degraded(cls, reason: DegradedReason) -> "_Outcome":
        return cls(output=None, model=None, fallback_used=False, degraded_reason=reason)


class OptimizeService:
    """Suggests a validated, behaviour-preserving rewrite of a stored snippet."""

    def __init__(
        self,
        *,
        database: Database,
        registry: ModelRegistry,
        runner: LLMRunner | None,
        cache: MemoryCache[CachedOptimization],
        settings: OptimizeSettings,
        optimize_enabled: bool,
    ) -> None:
        self._database = database
        self._registry = registry
        self._runner = runner
        self._cache = cache
        self._settings = settings
        self._optimize_enabled = optimize_enabled

    async def optimize(self, command: OptimizeCommand) -> OptimizationResult:
        """Suggest an optimized version. 404 while `FEATURE_OPTIMIZE_DIFF` is off."""
        if not self._optimize_enabled:
            raise NotFoundError("Optimization is not available.")
        requested = self._registry.resolve(command.model)
        source = await self._load(command.explanation_id)
        key = self._cache_key(source, requested.id)
        cached = self._cache.get(key)
        outcome = (
            _Outcome(output=cached.output, model=cached.model, fallback_used=False, cached=True)
            if cached is not None
            else await self._generate(source, requested)
        )
        self._remember(source, outcome)
        log.info(
            "optimization.completed",
            cached=outcome.cached,
            model=outcome.model,
            requested_model=requested.id,
            degraded_reason=outcome.degraded_reason,
        )
        return self._result(source, outcome, requested)

    def _remember(self, source: ExplanationResult, outcome: _Outcome) -> None:
        """Cache fresh, confident answers under the model that gave them."""
        output, model = outcome.output, outcome.model
        if output is None or model is None or outcome.cached or output.confidence == "low":
            return
        self._cache.set(self._cache_key(source, model), CachedOptimization(output, model))

    async def _load(self, explanation_id: str) -> ExplanationResult:
        async with self._database.read_session() as session:
            row = await ExplanationRepository(session).get(explanation_id)
        if row is None:
            raise NotFoundError("Explanation not found.")
        return result_from_rows(row.snippet, row)

    def _cache_key(self, source: ExplanationResult, model_id: str) -> str:
        return build_cache_key(
            code=source.code,
            language=source.language,
            model=model_id,
            prompt_version=self._settings.prompt_version,
        )

    async def _generate(self, source: ExplanationResult, requested: ModelSpec) -> _Outcome:
        if self._runner is None:
            return _Outcome.degraded("llm_not_configured")
        prompt = build_optimize_prompt(self._settings.prompt_version, source.code, source.analysis)
        try:
            first = await self._runner.call(requested, self._request(prompt))
        except (NoModelAvailableError, ModelRateLimitedError):
            return _Outcome.degraded("llm_unavailable")
        except UpstreamLLMError:
            return _Outcome.degraded("llm_error")
        report = self._validate(first, source)
        self._log_call(first, "ok" if report.ok else "invalid")
        if report.ok and report.output is not None:
            return _outcome(report.output, first)
        return await self._repair(source, prompt, first, report)

    async def _repair(
        self,
        source: ExplanationResult,
        prompt: Prompt,
        first: LLMCallOutcome,
        first_report: OptimizationReport,
    ) -> _Outcome:
        if self._runner is None:
            return _Outcome.degraded("llm_not_configured")
        repair_prompt = build_repair_prompt(prompt, first.result.content, first_report.errors)
        try:
            second = await self._runner.call(
                first.model, self._request(repair_prompt), allow_fallback=False
            )
        except UpstreamLLMError:
            return _Outcome.degraded("invalid_output")
        report = self._validate(second, source)
        self._log_call(second, "repaired" if report.ok else "invalid")
        if report.ok and report.output is not None:
            return _outcome(report.output, second, first.requested_model)
        # Generated code that failed validation is never shown, not even with low confidence.
        return _Outcome.degraded("invalid_output")

    def _validate(self, outcome: LLMCallOutcome, source: ExplanationResult) -> OptimizationReport:
        return validate_optimization(
            outcome.result.content, source.code, source.analysis, self._settings.limits
        )

    def _request(self, prompt: Prompt) -> LLMRequest:
        return LLMRequest(
            system=prompt.system,
            messages=prompt.messages,
            schema=OPTIMIZATION_SCHEMA,
            max_tokens=self._settings.max_tokens,
            temperature=self._settings.temperature,
        )

    def _log_call(self, outcome: LLMCallOutcome, validation_result: str) -> None:
        log.info(
            "llm.call",
            model=outcome.model.id,
            requested_model=outcome.requested_model,
            fallback_used=outcome.fallback_used,
            prompt_version=self._settings.prompt_version,
            input_tokens=outcome.result.input_tokens,
            output_tokens=outcome.result.output_tokens,
            latency_ms=outcome.result.latency_ms,
            retries=outcome.retries,
            validation_result=validation_result,
            ratelimit_remaining_tokens=outcome.result.rate_limit.remaining_tokens,
        )

    def _result(
        self, source: ExplanationResult, outcome: _Outcome, requested: ModelSpec
    ) -> OptimizationResult:
        output = outcome.output
        status: ExplanationStatus = (
            "degraded"
            if output is None
            else "low_confidence"
            if output.confidence == "low"
            else "ok"
        )
        return OptimizationResult(
            explanation_id=source.id,
            status=status,
            degraded_reason=outcome.degraded_reason,
            language=source.language,
            original_code=source.code,
            optimized_code=output.optimized_code if output else None,
            changes=tuple(output.changes) if output else (),
            confidence=output.confidence if output else None,
            assumptions=tuple(output.assumptions) if output else (),
            meta=ExplanationMeta(
                model=outcome.model if output else None,
                requested_model=requested.id,
                fallback_used=outcome.fallback_used,
                prompt_version=self._settings.prompt_version,
                cached=outcome.cached,
            ),
            redaction_count=source.redaction_count,
        )


def _outcome(
    output: OptimizationOutput, call: LLMCallOutcome, requested_model: str | None = None
) -> _Outcome:
    requested = requested_model or call.requested_model
    return _Outcome(output=output, model=call.model.id, fallback_used=call.model.id != requested)
