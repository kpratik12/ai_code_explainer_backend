"""Explanation endpoints: explain, history, single result, optimize, feedback."""

from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, Request, status

from app.api.v1.deps import (
    OptionalSessionId,
    RequiredSessionId,
    get_explain_service,
    get_feedback_service,
    get_history_service,
    get_optimize_service,
)
from app.api.v1.schemas.common import problem_responses
from app.api.v1.schemas.explanations import (
    ExplainRequest,
    ExplanationResponse,
    FeedbackRequest,
    FeedbackResponse,
    HistoryResponse,
    OptimizationResponse,
    OptimizeRequest,
)
from app.core.rate_limit import GLOBAL_SCOPE, explain_limit, feedback_limit, global_limit, limiter
from app.services.explain import ExplainCommand, ExplainService
from app.services.feedback import FeedbackCommand, FeedbackService
from app.services.history import HistoryService
from app.services.optimize import OptimizeCommand, OptimizeService

router = APIRouter(prefix="/api/v1/explanations", tags=["explanations"])

MAX_ID_LENGTH = 40
MAX_CURSOR_LENGTH = 200
DEFAULT_PAGE_SIZE = 20
MAX_PAGE_SIZE = 50

ExplanationId = Annotated[str, Path(min_length=1, max_length=MAX_ID_LENGTH)]


@router.post(
    "",
    response_model=ExplanationResponse,
    status_code=status.HTTP_200_OK,
    summary="Explain a Python or JavaScript snippet",
    description=(
        "Returns 2-4 sentences linked to AST segments. If the LLM is unavailable the response "
        'is still 200, with `status: "degraded"` and the AST analysis only.'
    ),
    responses=problem_responses(400, 413, 422, 429),
)
@limiter.shared_limit(global_limit, scope=GLOBAL_SCOPE)
@limiter.limit(explain_limit)
async def create_explanation(
    request: Request,
    body: ExplainRequest,
    service: Annotated[ExplainService, Depends(get_explain_service)],
    session_id: OptionalSessionId = None,
) -> ExplanationResponse:
    """Explain code."""
    result = await service.explain(
        ExplainCommand(
            code=body.code, language=body.language, model=body.model, session_id=session_id
        )
    )
    return ExplanationResponse.from_result(result)


@router.get(
    "",
    response_model=HistoryResponse,
    summary="List this session's explanations (newest first)",
    responses=problem_responses(404, 422, 429),
)
@limiter.shared_limit(global_limit, scope=GLOBAL_SCOPE)
async def list_explanations(
    request: Request,
    service: Annotated[HistoryService, Depends(get_history_service)],
    session_id: RequiredSessionId,
    limit: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = DEFAULT_PAGE_SIZE,
    cursor: Annotated[str | None, Query(max_length=MAX_CURSOR_LENGTH)] = None,
) -> HistoryResponse:
    """History page (404 while FEATURE_HISTORY is off)."""
    page = await service.list_for_session(session_id, cursor=cursor, limit=limit)
    return HistoryResponse.from_page(page)


@router.get(
    "/{explanation_id}",
    response_model=ExplanationResponse,
    summary="Get one explanation result",
    responses=problem_responses(404, 422, 429),
)
@limiter.shared_limit(global_limit, scope=GLOBAL_SCOPE)
async def get_explanation(
    request: Request,
    explanation_id: ExplanationId,
    service: Annotated[HistoryService, Depends(get_history_service)],
) -> ExplanationResponse:
    """A stored result by ID."""
    return ExplanationResponse.from_result(await service.get(explanation_id))


@router.post(
    "/{explanation_id}/optimize",
    response_model=OptimizationResponse,
    status_code=status.HTTP_200_OK,
    summary="Suggest an optimized version of an explained snippet",
    description=(
        "Returns an AI suggestion that parsed in the same language and kept every function and "
        "class name. It is never executed, so its behaviour is not verified. If the LLM is "
        'unavailable or its answer fails validation, the response is 200 with `status: "degraded"`'
        " and no `optimized_code`. 404 while FEATURE_OPTIMIZE_DIFF is off."
    ),
    responses=problem_responses(404, 422, 429),
)
@limiter.shared_limit(global_limit, scope=GLOBAL_SCOPE)
@limiter.limit(explain_limit)
async def create_optimization(
    request: Request,
    explanation_id: ExplanationId,
    body: OptimizeRequest,
    service: Annotated[OptimizeService, Depends(get_optimize_service)],
) -> OptimizationResponse:
    """Suggest an optimized version of the stored code."""
    result = await service.optimize(
        OptimizeCommand(explanation_id=explanation_id, model=body.model)
    )
    return OptimizationResponse.from_result(result)


@router.post(
    "/{explanation_id}/feedback",
    response_model=FeedbackResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Rate an explanation",
    responses=problem_responses(404, 413, 422, 429),
)
@limiter.shared_limit(global_limit, scope=GLOBAL_SCOPE)
@limiter.limit(feedback_limit)
async def create_feedback(
    request: Request,
    explanation_id: ExplanationId,
    body: FeedbackRequest,
    service: Annotated[FeedbackService, Depends(get_feedback_service)],
    session_id: OptionalSessionId = None,
) -> FeedbackResponse:
    """Store feedback (404 while FEATURE_FEEDBACK is off)."""
    result = await service.submit(
        FeedbackCommand(
            explanation_id=explanation_id,
            rating=body.rating,
            comment=body.comment,
            session_id=session_id,
        )
    )
    return FeedbackResponse.from_result(result)
