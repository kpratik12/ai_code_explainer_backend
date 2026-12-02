"""FastAPI dependency providers. Services come from the container built in `lifespan`.

Rate limits are applied with `app.core.rate_limit.limiter` decorators on the routes
(slowapi binds limits at decoration time).
"""

from typing import Annotated

from fastapi import Depends, Header, Request

from app.api.v1.schemas.explanations import SESSION_ID_PATTERN
from app.services.analyze import AnalyzeService
from app.services.container import ServiceContainer
from app.services.explain import ExplainService
from app.services.feedback import FeedbackService
from app.services.health import HealthService
from app.services.history import HistoryService
from app.services.models import ModelCatalogService
from app.services.optimize import OptimizeService


def get_container(request: Request) -> ServiceContainer:
    """Return the service container stored on the app during startup."""
    container = request.app.state.services
    if not isinstance(container, ServiceContainer):
        raise TypeError("Service container is not initialised")
    return container


Container = Annotated[ServiceContainer, Depends(get_container)]


def get_health_service(container: Container) -> HealthService:
    """Readiness checks."""
    return container.health


def get_analyze_service(container: Container) -> AnalyzeService:
    """Preprocessing and AST analysis."""
    return container.analyze


def get_explain_service(container: Container) -> ExplainService:
    """The explain use case."""
    return container.explain


def get_optimize_service(container: Container) -> OptimizeService:
    """The optimize use case."""
    return container.optimize


def get_history_service(container: Container) -> HistoryService:
    """History and single-result reads."""
    return container.history


def get_feedback_service(container: Container) -> FeedbackService:
    """Feedback submission."""
    return container.feedback


def get_model_catalog(container: Container) -> ModelCatalogService:
    """The selectable model list."""
    return container.models


OptionalSessionId = Annotated[
    str | None,
    Header(
        alias="X-Session-Id",
        pattern=SESSION_ID_PATTERN,
        description="Anonymous browser session ID (groups history).",
    ),
]
RequiredSessionId = Annotated[
    str,
    Header(alias="X-Session-Id", pattern=SESSION_ID_PATTERN, description="Anonymous session ID."),
]
