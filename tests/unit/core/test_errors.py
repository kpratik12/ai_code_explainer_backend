from collections.abc import AsyncIterator

import httpx
import pytest
from fastapi import FastAPI
from pydantic import BaseModel

from app.core.errors import (
    PROBLEM_MEDIA_TYPE,
    NotFoundError,
    RateLimitedError,
    register_error_handlers,
)
from app.core.logging import TraceIdMiddleware


class _Body(BaseModel):
    code: str


def _build_app() -> FastAPI:
    app = FastAPI()
    app.add_middleware(TraceIdMiddleware)
    register_error_handlers(app)

    @app.get("/missing")
    async def missing() -> None:
        raise NotFoundError("Explanation not found.")

    @app.get("/limited")
    async def limited() -> None:
        raise RateLimitedError("Slow down.", retry_after_s=7)

    @app.get("/boom")
    async def boom() -> None:
        raise RuntimeError("secret internals")

    @app.post("/echo")
    async def echo(body: _Body) -> str:
        return body.code

    return app


@pytest.fixture
async def client() -> AsyncIterator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(app=_build_app(), raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as http:
        yield http


async def test_app_error_renders_problem_json_with_trace_id(client: httpx.AsyncClient) -> None:
    response = await client.get("/missing")

    body = response.json()
    assert response.status_code == 404
    assert response.headers["content-type"] == PROBLEM_MEDIA_TYPE
    assert body["type"] == "/problems/not-found"
    assert body["detail"] == "Explanation not found."
    assert body["trace_id"] == response.headers["x-trace-id"]


async def test_rate_limited_error_sets_retry_after(client: httpx.AsyncClient) -> None:
    response = await client.get("/limited")

    assert response.status_code == 429
    assert response.headers["retry-after"] == "7"
    assert response.json()["retry_after"] == 7


async def test_unexpected_error_hides_internals(client: httpx.AsyncClient) -> None:
    response = await client.get("/boom")

    assert response.status_code == 500
    assert "secret internals" not in response.text
    assert response.json()["type"] == "/problems/internal-error"


async def test_validation_error_omits_submitted_input(client: httpx.AsyncClient) -> None:
    response = await client.post("/echo", json={"code": 123, "extra": "user-code-here"})

    assert response.status_code == 422
    assert "user-code-here" not in response.text
    assert "123" not in response.text
    assert response.json()["errors"][0]["loc"] == ["body", "code"]


async def test_unknown_route_returns_problem_json(client: httpx.AsyncClient) -> None:
    response = await client.get("/nope")

    assert response.status_code == 404
    assert response.headers["content-type"] == PROBLEM_MEDIA_TYPE
