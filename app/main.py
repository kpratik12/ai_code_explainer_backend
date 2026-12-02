"""Application factory: middleware, routers and lifespan. No business logic here."""

from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from slowapi.errors import RateLimitExceeded

from app.api.v1.routes import analyze, explanations, health, models
from app.cache.memory import MemoryCache
from app.core.clock import Clock, SystemClock
from app.core.config import Settings, get_settings
from app.core.errors import register_error_handlers
from app.core.logging import TraceIdMiddleware, configure_logging
from app.core.rate_limit import configure_rate_limits, handle_rate_limit_exceeded, limiter
from app.core.security import InputLimits, RequestSizeLimitMiddleware
from app.db.session import Database
from app.llm.adapters.groq import GroqProvider, create_groq_client
from app.llm.models import BreakerPolicy, ModelRegistry
from app.llm.prompt_builder import load_prompt
from app.llm.provider import LLMProvider
from app.llm.validator import CodeLimits
from app.services.analyze import AnalyzeService
from app.services.container import ServiceContainer
from app.services.explain import CachedExplanation, ExplainService, ExplainSettings
from app.services.feedback import FeedbackService
from app.services.health import HealthService
from app.services.history import HistoryService
from app.services.llm_runner import LLMRunner, RetryPolicy
from app.services.models import ModelCatalogService
from app.services.optimize import CachedOptimization, OptimizeService, OptimizeSettings

API_TITLE = "Code Explainer API"
API_VERSION = "1.0.0"


def create_app(
    settings: Settings | None = None,
    *,
    llm_provider: LLMProvider | None = None,
    clock: Clock | None = None,
) -> FastAPI:
    """Build the app. Shared clients are created in `lifespan`, never per request.

    `llm_provider` overrides the Groq provider (tests pass a `FakeProvider`).
    """
    app_settings = settings or get_settings()
    app_clock = clock or SystemClock()
    configure_logging(app_settings)
    configure_rate_limits(app_settings)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        async with AsyncExitStack() as stack:
            app.state.services = await _build_services(app_settings, app_clock, llm_provider, stack)
            yield

    app = FastAPI(title=API_TITLE, version=API_VERSION, lifespan=lifespan)
    app.state.limiter = limiter
    _add_middleware(app, app_settings)
    register_error_handlers(app)
    app.add_exception_handler(RateLimitExceeded, handle_rate_limit_exceeded)
    for router in (health.router, explanations.router, analyze.router, models.router):
        app.include_router(router)
    return app


def _add_middleware(app: FastAPI, settings: Settings) -> None:
    # Added inner → outer: the trace-ID middleware wraps everything.
    app.add_middleware(RequestSizeLimitMiddleware, max_bytes=settings.max_request_bytes)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_allowed_origins,
        allow_methods=["GET", "POST"],
        allow_headers=["Content-Type", "X-Session-Id"],
        expose_headers=["X-Trace-Id", "Retry-After"],
    )
    app.add_middleware(TraceIdMiddleware)


async def _build_services(
    settings: Settings, clock: Clock, provider: LLMProvider | None, stack: AsyncExitStack
) -> ServiceContainer:
    registry = ModelRegistry.from_file(
        settings.models_config_path,
        clock,
        BreakerPolicy(
            failure_threshold=settings.llm_breaker_failure_threshold,
            open_s=settings.llm_breaker_open_s,
        ),
        default_override=settings.llm_default_model,
        require_eval=settings.is_production,
    )
    # Fail fast on a missing prompt file.
    load_prompt(settings.prompt_explain_version)
    load_prompt(settings.prompt_optimize_version)
    database = Database(settings.database_url)
    stack.push_async_callback(database.dispose)
    llm = provider or await _groq_provider(settings, stack)
    runner = (
        LLMRunner(
            llm,
            registry,
            RetryPolicy(
                max_retries=settings.llm_max_retries, backoff_base_s=settings.llm_backoff_base_s
            ),
            auto_fallback=settings.llm_auto_fallback,
        )
        if llm is not None
        else None
    )
    analyzer = AnalyzeService(
        InputLimits(max_bytes=settings.max_code_bytes, max_lines=settings.max_code_lines)
    )
    explain = ExplainService(
        database=database,
        analyzer=analyzer,
        registry=registry,
        runner=runner,
        cache=MemoryCache[CachedExplanation](settings.cache_ttl_seconds),
        clock=clock,
        settings=ExplainSettings(
            prompt_version=settings.prompt_explain_version,
            temperature=settings.llm_temperature,
            max_tokens=settings.llm_max_tokens,
            auto_fallback=settings.llm_auto_fallback,
        ),
    )
    return ServiceContainer(
        settings=settings,
        database=database,
        health=HealthService(database),
        analyze=analyzer,
        explain=explain,
        optimize=_optimize_service(settings, database, registry, runner),
        history=HistoryService(database, history_enabled=settings.feature_history),
        feedback=FeedbackService(database, clock, feedback_enabled=settings.feature_feedback),
        models=ModelCatalogService(registry),
    )


def _optimize_service(
    settings: Settings, database: Database, registry: ModelRegistry, runner: LLMRunner | None
) -> OptimizeService:
    return OptimizeService(
        database=database,
        registry=registry,
        runner=runner,
        cache=MemoryCache[CachedOptimization](settings.cache_ttl_seconds),
        settings=OptimizeSettings(
            prompt_version=settings.prompt_optimize_version,
            temperature=settings.llm_temperature,
            max_tokens=settings.llm_optimize_max_tokens,
            limits=CodeLimits(max_bytes=settings.max_code_bytes, max_lines=settings.max_code_lines),
        ),
        optimize_enabled=settings.feature_optimize_diff,
    )


async def _groq_provider(settings: Settings, stack: AsyncExitStack) -> LLMProvider | None:
    if settings.groq_api_key is None:
        return None  # no key: explanations are served degraded (AST only)
    client = create_groq_client(settings.groq_api_key, settings.llm_timeout_s)
    stack.push_async_callback(client.close)
    return GroqProvider(client)
