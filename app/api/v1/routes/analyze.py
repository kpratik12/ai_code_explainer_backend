"""POST /analyze: AST analysis only (no LLM), for live highlighting and syntax markers."""

from typing import Annotated

from fastapi import APIRouter, Depends, Request

from app.api.v1.deps import get_analyze_service
from app.api.v1.schemas.analysis import AnalyzeRequest, AnalyzeResponse
from app.api.v1.schemas.common import problem_responses
from app.core.rate_limit import GLOBAL_SCOPE, analyze_limit, global_limit, limiter
from app.services.analyze import AnalyzeService

router = APIRouter(prefix="/api/v1", tags=["analysis"])


@router.post(
    "/analyze",
    response_model=AnalyzeResponse,
    summary="Analyse code without calling the LLM",
    responses=problem_responses(400, 413, 422, 429),
)
@limiter.shared_limit(global_limit, scope=GLOBAL_SCOPE)
@limiter.limit(analyze_limit)
async def analyze(
    request: Request,
    body: AnalyzeRequest,
    service: Annotated[AnalyzeService, Depends(get_analyze_service)],
) -> AnalyzeResponse:
    """Segments, symbols and syntax errors for the (redacted) code."""
    return AnalyzeResponse.from_prepared(await service.prepare(body.code, body.language))
