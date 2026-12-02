"""Domain error hierarchy and RFC 9457 problem+json handlers."""

from collections.abc import Mapping, Sequence
from typing import ClassVar

import structlog
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

log = structlog.get_logger(__name__)

PROBLEM_MEDIA_TYPE = "application/problem+json"
PROBLEM_TYPE_PREFIX = "/problems/"


class AppError(Exception):
    """Base class for errors that map to a problem+json response."""

    status: ClassVar[int] = 500
    type_slug: ClassVar[str] = "internal-error"
    title: ClassVar[str] = "Internal server error"

    def __init__(
        self,
        detail: str,
        *,
        extensions: Mapping[str, object] | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> None:
        super().__init__(detail)
        self.detail = detail
        self.extensions: dict[str, object] = dict(extensions or {})
        self.headers: dict[str, str] = dict(headers or {})


class ValidationError(AppError):
    """The request is well-formed but semantically invalid."""

    status = 422
    type_slug = "validation-error"
    title = "Validation error"


class CodeSyntaxError(AppError):
    """The submitted code does not parse, so it cannot be explained."""

    status = 422
    type_slug = "code-syntax-error"
    title = "Code has syntax errors"


class LanguageUndetectedError(AppError):
    """The language was not given and could not be detected."""

    status = 400
    type_slug = "language-undetected"
    title = "Language could not be detected"


class InputTooLargeError(AppError):
    """The submitted code or request body exceeds the configured limits."""

    status = 413
    type_slug = "input-too-large"
    title = "Input too large"


class NotFoundError(AppError):
    """The requested resource does not exist (or is not visible to the caller)."""

    status = 404
    type_slug = "not-found"
    title = "Not found"


class RateLimitedError(AppError):
    """The client exceeded a rate limit."""

    status = 429
    type_slug = "rate-limited"
    title = "Too many requests"

    def __init__(self, detail: str, *, retry_after_s: int) -> None:
        super().__init__(
            detail,
            extensions={"retry_after": retry_after_s},
            headers={"Retry-After": str(retry_after_s)},
        )


class ServiceUnavailableError(AppError):
    """A dependency needed to serve the request is not ready."""

    status = 503
    type_slug = "service-unavailable"
    title = "Service unavailable"


class UpstreamLLMError(AppError):
    """The LLM provider failed. Explain turns this into a degraded response."""

    status = 502
    type_slug = "upstream-llm-error"
    title = "LLM provider error"

    def __init__(self, detail: str, *, retryable: bool, model: str | None = None) -> None:
        super().__init__(detail)
        self.retryable = retryable
        self.model = model


class ModelRateLimitedError(UpstreamLLMError):
    """The provider rate-limited one model (HTTP 429). Never retried on the same model."""

    type_slug = "model-rate-limited"
    title = "Model rate-limited"

    def __init__(self, model: str, retry_after_s: float | None) -> None:
        super().__init__(f"Model {model} is rate-limited.", retryable=False, model=model)
        self.retry_after_s = retry_after_s


class ModelUnavailableError(UpstreamLLMError):
    """The model does not exist, was decommissioned, or is unavailable right now."""

    type_slug = "model-unavailable"
    title = "Model unavailable"

    def __init__(self, model: str, *, permanent: bool) -> None:
        super().__init__(f"Model {model} is unavailable.", retryable=False, model=model)
        self.permanent = permanent


class NoModelAvailableError(UpstreamLLMError):
    """Every candidate model is rate-limited, circuit-open or disabled."""

    type_slug = "no-model-available"
    title = "No model available"

    def __init__(self, detail: str) -> None:
        super().__init__(detail, retryable=False)


def current_trace_id() -> str | None:
    """Return the trace ID bound by the logging middleware, if any."""
    trace_id = structlog.contextvars.get_contextvars().get("trace_id")
    return trace_id if isinstance(trace_id, str) else None


def problem_response(
    *,
    status: int,
    type_slug: str,
    title: str,
    detail: str,
    extensions: Mapping[str, object] | None = None,
    headers: Mapping[str, str] | None = None,
) -> JSONResponse:
    """Build an RFC 9457 problem+json response with the current trace ID."""
    body: dict[str, object] = {
        "type": f"{PROBLEM_TYPE_PREFIX}{type_slug}",
        "title": title,
        "status": status,
        "detail": detail,
        "trace_id": current_trace_id(),
    }
    body.update(extensions or {})
    return JSONResponse(
        body, status_code=status, media_type=PROBLEM_MEDIA_TYPE, headers=dict(headers or {})
    )


def _sanitize_validation_errors(errors: Sequence[object]) -> list[dict[str, object]]:
    # FastAPI errors carry the raw `input`, which may contain user code. Keep only safe keys.
    sanitized: list[dict[str, object]] = []
    for error in errors:
        if isinstance(error, Mapping):
            sanitized.append(
                {
                    "loc": list(error.get("loc", ())),
                    "msg": error.get("msg"),
                    "type": error.get("type"),
                }
            )
    return sanitized


async def _handle_app_error(request: Request, exc: Exception) -> JSONResponse:
    if not isinstance(exc, AppError):
        return await _handle_unexpected(request, exc)
    return problem_response(
        status=exc.status,
        type_slug=exc.type_slug,
        title=exc.title,
        detail=exc.detail,
        extensions=exc.extensions,
        headers=exc.headers,
    )


async def _handle_request_validation(request: Request, exc: Exception) -> JSONResponse:
    if not isinstance(exc, RequestValidationError):
        return await _handle_unexpected(request, exc)
    return problem_response(
        status=ValidationError.status,
        type_slug=ValidationError.type_slug,
        title=ValidationError.title,
        detail="The request is invalid.",
        extensions={"errors": _sanitize_validation_errors(exc.errors())},
    )


async def _handle_http_exception(request: Request, exc: Exception) -> JSONResponse:
    if not isinstance(exc, StarletteHTTPException):
        return await _handle_unexpected(request, exc)
    return problem_response(
        status=exc.status_code,
        type_slug="http-error",
        title=str(exc.detail),
        detail=str(exc.detail),
        headers=exc.headers,
    )


async def _handle_unexpected(_: Request, exc: Exception) -> JSONResponse:
    log.exception("request.unhandled_error", error_type=type(exc).__name__)
    return problem_response(
        status=AppError.status,
        type_slug=AppError.type_slug,
        title=AppError.title,
        detail="An unexpected error occurred.",
    )


def register_error_handlers(app: FastAPI) -> None:
    """Install problem+json handlers for domain, validation, HTTP and unexpected errors."""
    app.add_exception_handler(AppError, _handle_app_error)
    app.add_exception_handler(RequestValidationError, _handle_request_validation)
    app.add_exception_handler(StarletteHTTPException, _handle_http_exception)
    app.add_exception_handler(Exception, _handle_unexpected)
