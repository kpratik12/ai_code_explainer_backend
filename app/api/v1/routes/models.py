"""GET /models: the Groq model allowlist with live availability."""

from typing import Annotated

from fastapi import APIRouter, Depends, Request

from app.api.v1.deps import get_model_catalog
from app.api.v1.schemas.common import problem_responses
from app.api.v1.schemas.models import ModelSchema, ModelsResponse
from app.core.rate_limit import GLOBAL_SCOPE, global_limit, limiter
from app.services.models import ModelCatalogService

router = APIRouter(prefix="/api/v1", tags=["models"])


@router.get(
    "/models",
    response_model=ModelsResponse,
    summary="List selectable models",
    responses=problem_responses(429),
)
@limiter.shared_limit(global_limit, scope=GLOBAL_SCOPE)
async def list_models(
    request: Request,
    catalog: Annotated[ModelCatalogService, Depends(get_model_catalog)],
) -> ModelsResponse:
    """Enabled models, the default flag and current availability."""
    return ModelsResponse(models=[ModelSchema.from_info(info) for info in catalog.list_models()])
