"""Shared API schemas: problem+json body and documented error responses."""

from typing import Any

from pydantic import BaseModel, ConfigDict


class ProblemDetails(BaseModel):
    """RFC 9457 problem details. Extra members (e.g. `errors`, `retry_after`) may appear."""

    model_config = ConfigDict(extra="allow")

    type: str
    title: str
    status: int
    detail: str
    trace_id: str | None


_DESCRIPTIONS: dict[int, str] = {
    400: "Bad request",
    404: "Not found",
    413: "Input too large",
    422: "Validation error",
    429: "Rate limited (see `Retry-After`)",
    503: "Service unavailable",
}


# reason: `Any` matches the type of FastAPI's `responses=` parameter.
def problem_responses(*status_codes: int) -> dict[int | str, dict[str, Any]]:
    """Return a FastAPI `responses=` mapping documenting problem+json errors."""
    return {
        code: {
            "model": ProblemDetails,
            "description": _DESCRIPTIONS[code],
            "content": {"application/problem+json": {}},
        }
        for code in status_codes
    }
