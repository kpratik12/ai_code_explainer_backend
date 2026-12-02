"""Model catalog use case: the selectable Groq models and their availability."""

from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from app.llm.models import ModelRegistry


@dataclass(frozen=True, slots=True)
class ModelInfo:
    """A model the user may pick."""

    id: str
    label: str
    description: str | None
    status: Literal["production", "preview"]
    is_default: bool
    available: bool
    available_after: datetime | None


class ModelCatalogService:
    """Lists enabled models (never disabled ones)."""

    def __init__(self, registry: ModelRegistry) -> None:
        self._registry = registry

    def list_models(self) -> list[ModelInfo]:
        """Enabled models with live availability."""
        models: list[ModelInfo] = []
        for entry in self._registry.enabled_entries():
            availability = self._registry.availability(entry.id)
            models.append(
                ModelInfo(
                    id=entry.id,
                    label=entry.label,
                    description=entry.description,
                    status=entry.status,
                    is_default=entry.id == self._registry.default_id,
                    available=availability.available,
                    available_after=availability.available_after,
                )
            )
        return models
