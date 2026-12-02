"""Liveness and readiness endpoints."""

from typing import Annotated

from fastapi import APIRouter, Depends

from app.api.v1.deps import get_health_service
from app.api.v1.schemas.common import problem_responses
from app.api.v1.schemas.health import HealthResponse
from app.services.health import HealthService

router = APIRouter(tags=["health"])


@router.get("/healthz", response_model=HealthResponse, summary="Liveness probe")
async def healthz() -> HealthResponse:
    """Return 200 while the process is up. Checks no dependencies."""
    return HealthResponse(status="ok")


@router.get(
    "/readyz",
    response_model=HealthResponse,
    summary="Readiness probe",
    responses=problem_responses(503),
)
async def readyz(health: Annotated[HealthService, Depends(get_health_service)]) -> HealthResponse:
    """Return 200 when the database and model registry are ready, else 503."""
    await health.check_ready()
    return HealthResponse(status="ok")
