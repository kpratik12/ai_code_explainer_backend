"""GET /models schemas."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel

from app.services.models import ModelInfo


class ModelSchema(BaseModel):
    """A selectable Groq model. `available_after` is set while it is temporarily unavailable."""

    id: str
    label: str
    description: str | None
    status: Literal["production", "preview"]
    is_default: bool
    available: bool
    available_after: datetime | None

    @classmethod
    def from_info(cls, info: ModelInfo) -> "ModelSchema":
        """Map a catalog entry to the API contract."""
        return cls(
            id=info.id,
            label=info.label,
            description=info.description,
            status=info.status,
            is_default=info.is_default,
            available=info.available,
            available_after=info.available_after,
        )


class ModelsResponse(BaseModel):
    """Enabled models, in display order."""

    models: list[ModelSchema]
