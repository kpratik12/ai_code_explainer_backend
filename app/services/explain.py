"""Explain use case: preprocess → AST → cache → prompt → LLM → validate → persist.

An LLM failure never fails the request: it returns `status="degraded"` with the AST
analysis only.
"""

import hashlib
import time
from dataclasses import dataclass, replace

import structlog
from sqlalchemy.exc import SQLAlchemyError

from app.analysis.base import Language
from app.cache.keys import build_cache_key
from app.cache.memory import MemoryCache
from app.core.clock import Clock
from app.core.errors import (
    CodeSyntaxError,
    ModelRateLimitedError,
    NoModelAvailableError,
    UpstreamLLMError,
)
from app.core.ids import new_id
from app.db.models import Explanation, Snippet
from app.db.repositories.explanations import ExplanationRepository
from app.db.session import Database
from app.llm.models import ModelRegistry
from app.llm.prompt_builder import Prompt, build_explain_prompt, build_repair_prompt
from app.llm.provider import ModelSpec
from app.llm.schemas import EXPLANATION_SCHEMA, ExplanationOutput
from app.llm.validator import ValidationReport, sanitize_explanation, validate_explanation
from app.services.analyze import AnalyzeService, PreparedSnippet
from app.services.llm_runner import LLMCallOutcome, LLMRequest, LLMRunner
from app.services.results import (
    DegradedReason,
    ExplanationResult,
    ExplanationStatus,
    result_from_rows,
)

log = structlog.get_logger(__name__)

MS_PER_SECOND = 1000


@dataclass(frozen=True, slots=True)
class ExplainCommand:
    """A request to explain code."""

    code: str
    language: Language | None
    model: str | None
    session_id: str | None


@dataclass(frozen=True, slots=True)
class CachedExplanation:
    """A validated answer that may be reused for identical code, language, model, prompt."""

    output: ExplanationOutput
    model: str


@dataclass(frozen=True, slots=True)
class Generation:
    """The outcome of producing an explanation (from the LLM or the cache)."""

    status: ExplanationStatus
    output: ExplanationOutput | None
    model: str | None
    fallback_used: bool
    cached: bool = False
    degraded_reason: DegradedReason | None = None
    input_tokens: int = 0
    output_tokens: int = 0

    @classmethod
    def degraded(cls, reason: DegradedReason, model: str | None = None) -> "Generation":
        """An AST-only result."""
        return cls(
            status="degraded",
            output=None,
            model=model,
            fallback_used=False,
            degraded_reason=reason,
        )


@dataclass(frozen=True, slots=True)
class ExplainSettings:
    """Tunables for the explain use case."""

    prompt_version: str
    temperature: float
    max_tokens: int
    auto_fallback: bool


class ExplainService:
    """Produces grounded explanations, with caching and graceful degradation."""

    def __init__(
        self,
        *,
        database: Database,
        analyzer: AnalyzeService,
        registry: ModelRegistry,
        runner: LLMRunner | None,
        cache: MemoryCache[CachedExplanation],
        clock: Clock,
        settings: ExplainSettings,
    ) -> None:
        self._database = database
        self._analyzer = analyzer
        self._registry = registry
        self._runner = runner
        self._cache = cache
        self._clock = clock
        self._settings = settings

    async def explain(self, command: ExplainCommand) -> ExplanationResult:
        """Explain `command.code`. Raises only for invalid input, never for LLM failures."""
        started = time.perf_counter()
        requested = self._registry.resolve(command.model)
        prepared = await self._analyzer.prepare(command.code, command.language)
        if not prepared.analysis.is_valid:
            raise CodeSyntaxError(
                "The code has syntax errors, so it cannot be explained.",
                extensions={
                    "errors": [issue.model_dump() for issue in prepared.analysis.syntax_errors]
                },
            )
        request_key = self._cache_key(prepared, requested.id) if command.session_id else None
        if command.session_id is not None and request_key is not None:
            reused = await self._reuse_session_entry(command.session_id, request_key)
            if reused is not None:
                log.info(
                    "explanation.reused", model=reused.meta.model, requested_model=requested.id
                )
                return reused
        generation = await self._cached_generation(prepared, requested)
        if generation is None:
            generation = await self._generate(prepared, requested)
        latency_ms = round((time.perf_counter() - started) * MS_PER_SECOND)
        result = await self._persist(
            prepared,
            generation,
            requested,
            session_id=command.session_id,
            request_key=request_key,
            latency_ms=latency_ms,
        )
        log.info(
            "explanation.completed",
            status=result.status,
            cached=generation.cached,
            model=generation.model,
            requested_model=requested.id,
            latency_ms=latency_ms,
        )
        return result

    # --- cache -------------------------------------------------------------------

    def _cache_key(self, prepared: PreparedSnippet, model_id: str) -> str:
        return build_cache_key(
            code=prepared.code,
            language=prepared.language,
            model=model_id,
            prompt_version=self._settings.prompt_version,
        )

    def _cache_candidates(self, requested: ModelSpec) -> list[str]:
        candidates = [requested.id]
        if self._settings.auto_fallback and not self._registry.is_available(requested.id):
            fallback = self._registry.first_available_fallback(exclude=requested.id)
            if fallback is not None:
                candidates.append(fallback.id)
        return candidates

    async def _cached_generation(
        self, prepared: PreparedSnippet, requested: ModelSpec
    ) -> Generation | None:
        for model_id in self._cache_candidates(requested):
            try:
                cached = await self._lookup(self._cache_key(prepared, model_id))
            except SQLAlchemyError as exc:
                log.warning("cache.lookup_failed", error_type=type(exc).__name__)
                return None
            if cached is not None:
                return Generation(
                    status="ok",
                    output=cached.output,
                    model=cached.model,
                    fallback_used=cached.model != requested.id,
                    cached=True,
                )
        return None

    async def _lookup(self, key: str) -> CachedExplanation | None:
        hit = self._cache.get(key)
        if hit is not None:
            return hit
        async with self._database.read_session() as session:
            row = await ExplanationRepository(session).get_by_cache_key(key)
        if row is None or row.explanation_json is None or row.model is None:
            return None
        cached = CachedExplanation(
            output=ExplanationOutput.model_validate(row.explanation_json), model=row.model
        )
        self._cache.set(key, cached)
        return cached

    # --- generation -----------------------------------------------------------------

    async def _generate(self, prepared: PreparedSnippet, requested: ModelSpec) -> Generation:
        if self._runner is None:
            return Generation.degraded("llm_not_configured")
        prompt = build_explain_prompt(
            self._settings.prompt_version, prepared.code, prepared.analysis
        )
        try:
            first = await self._runner.call(requested, self._request(prompt))
        except (NoModelAvailableError, ModelRateLimitedError):
            return Generation.degraded("llm_unavailable")
        except UpstreamLLMError:
            return Generation.degraded("llm_error")
        report = validate_explanation(first.result.content, prepared.analysis)
        self._log_call(first, "ok" if report.ok else "invalid")
        if report.ok and report.output is not None:
            return _generation(report.output, first)
        return await self._repair(prepared, prompt, first, report)

    async def _repair(
        self,
        prepared: PreparedSnippet,
        prompt: Prompt,
        first: LLMCallOutcome,
        first_report: ValidationReport,
    ) -> Generation:
        if self._runner is None:
            return Generation.degraded("llm_not_configured")
        repair_prompt = build_repair_prompt(prompt, first.result.content, first_report.errors)
        best = first_report.output
        tokens = (first.result.input_tokens, first.result.output_tokens)
        try:
            second = await self._runner.call(
                first.model, self._request(repair_prompt), allow_fallback=False
            )
        except UpstreamLLMError:
            second = None
        if second is not None:
            report = validate_explanation(second.result.content, prepared.analysis)
            self._log_call(second, "repaired" if report.ok else "invalid")
            tokens = (
                tokens[0] + second.result.input_tokens,
                tokens[1] + second.result.output_tokens,
            )
            if report.ok and report.output is not None:
                return replace(
                    _generation(report.output, second, first.requested_model),
                    input_tokens=tokens[0],
                    output_tokens=tokens[1],
                )
            best = report.output or best
        sanitized = sanitize_explanation(best, prepared.analysis) if best is not None else None
        if sanitized is None or not sanitized.sentences:
            return Generation.degraded("invalid_output")
        return replace(
            _generation(sanitized, first),
            status="low_confidence",
            input_tokens=tokens[0],
            output_tokens=tokens[1],
        )

    def _request(self, prompt: Prompt) -> LLMRequest:
        return LLMRequest(
            system=prompt.system,
            messages=prompt.messages,
            schema=EXPLANATION_SCHEMA,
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

    # --- history entries -------------------------------------------------------------

    async def _reuse_session_entry(
        self, session_id: str, request_key: str
    ) -> ExplanationResult | None:
        """Return this session's existing good answer for the same request, moved to the top.

        Only a clean `ok` answer from the requested model is reused. Degraded, low-confidence
        or fallback answers are regenerated (and their entry updated in place).
        """
        async with self._database.read_session() as session:
            entry = await ExplanationRepository(session).find_session_entry(session_id, request_key)
        if entry is None or entry.status != "ok" or entry.fallback_used:
            return None
        async with self._database.write_session() as session:
            current = await ExplanationRepository(session).find_session_entry(
                session_id, request_key
            )
            if current is None:
                return None
            now = self._clock.now()
            current.created_at = now
            current.snippet.created_at = now
            result = result_from_rows(current.snippet, current)
        return replace(result, meta=replace(result.meta, cached=True))

    # --- persistence ---------------------------------------------------------------

    async def _persist(
        self,
        prepared: PreparedSnippet,
        generation: Generation,
        requested: ModelSpec,
        *,
        session_id: str | None,
        request_key: str | None,
        latency_ms: int,
    ) -> ExplanationResult:
        now = self._clock.now()
        snippet = Snippet(
            id=new_id("snp", now),
            session_id=session_id,
            language=prepared.language,
            code=prepared.code,
            code_sha256=hashlib.sha256(prepared.code.encode("utf-8", "replace")).hexdigest(),
            line_count=prepared.analysis.line_count,
            redaction_count=prepared.redaction_count,
            created_at=now,
            request_key=request_key,
        )
        explanation = self._explanation_row(prepared, generation, requested, snippet)
        explanation.latency_ms = latency_ms
        async with self._database.write_session() as session:
            repository = ExplanationRepository(session)
            # Checked under the write lock, so concurrent identical requests share one entry.
            existing = (
                await repository.find_session_entry(session_id, request_key)
                if session_id is not None and request_key is not None
                else None
            )
            stored = existing if existing is not None else explanation
            key = explanation.cache_key
            owner = await repository.cache_key_owner(key) if key is not None else None
            if owner is not None and owner != stored.id:
                explanation.cache_key = None
            if existing is None:
                repository.add(snippet, explanation)
            else:
                repository.overwrite(existing, snippet, explanation)
            result = result_from_rows(stored.snippet if existing else snippet, stored)
        if stored.cache_key is not None and generation.output and generation.model:
            self._cache.set(
                stored.cache_key,
                CachedExplanation(output=generation.output, model=generation.model),
            )
        return result

    def _explanation_row(
        self,
        prepared: PreparedSnippet,
        generation: Generation,
        requested: ModelSpec,
        snippet: Snippet,
    ) -> Explanation:
        cacheable = generation.status == "ok" and not generation.cached and generation.model
        return Explanation(
            id=new_id("exp", snippet.created_at),
            snippet_id=snippet.id,
            cache_key=self._cache_key(prepared, generation.model)
            if cacheable and generation.model
            else None,
            status=generation.status,
            model=generation.model if generation.output is not None else None,
            requested_model=requested.id,
            fallback_used=generation.fallback_used,
            cached=generation.cached,
            prompt_version=self._settings.prompt_version,
            confidence=generation.output.confidence if generation.output else None,
            degraded_reason=generation.degraded_reason,
            explanation_json=generation.output.model_dump() if generation.output else None,
            analysis_json=prepared.analysis.model_dump(),
            input_tokens=generation.input_tokens,
            output_tokens=generation.output_tokens,
            latency_ms=0,  # set by the caller once the total is known
            created_at=snippet.created_at,
        )


def _generation(
    output: ExplanationOutput, outcome: LLMCallOutcome, requested_model: str | None = None
) -> Generation:
    requested = requested_model or outcome.requested_model
    status: ExplanationStatus = "low_confidence" if output.confidence == "low" else "ok"
    return Generation(
        status=status,
        output=output,
        model=outcome.model.id,
        fallback_used=outcome.model.id != requested,
        input_tokens=outcome.result.input_tokens,
        output_tokens=outcome.result.output_tokens,
    )
