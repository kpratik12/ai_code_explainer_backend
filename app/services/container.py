"""The set of services created once in `lifespan` and injected into routes."""

from dataclasses import dataclass

from app.core.config import Settings
from app.db.session import Database
from app.services.analyze import AnalyzeService
from app.services.explain import ExplainService
from app.services.feedback import FeedbackService
from app.services.health import HealthService
from app.services.history import HistoryService
from app.services.models import ModelCatalogService
from app.services.optimize import OptimizeService


@dataclass(frozen=True, slots=True)
class ServiceContainer:
    """Process-wide services. Built in `main.lifespan`, read via `api.v1.deps`."""

    settings: Settings
    database: Database
    health: HealthService
    analyze: AnalyzeService
    explain: ExplainService
    optimize: OptimizeService
    history: HistoryService
    feedback: FeedbackService
    models: ModelCatalogService
