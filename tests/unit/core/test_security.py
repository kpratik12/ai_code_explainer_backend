"""Secret fixtures are assembled at runtime so no literal credential exists in the repo."""

from collections.abc import AsyncIterator

import httpx
import pytest
from fastapi import FastAPI, Request
from hypothesis import given
from hypothesis import strategies as st

from app.core.errors import InputTooLargeError, register_error_handlers
from app.core.security import (
    InputLimits,
    RequestSizeLimitMiddleware,
    enforce_limits,
    mask_secret,
    redact_secrets,
)

AWS_KEY = "AKIA" + "Q" * 16
GITHUB_TOKEN = "ghp_" + "a1B2" * 9
GROQ_KEY = "gsk" + "_" + "Z9" * 12
SK_KEY = "sk-" + "proj-" + "x" * 24
STRIPE_KEY = "sk_" + "live_" + "9" * 20
SLACK_TOKEN = "xox" + "b-" + "1234567890-abcdef"
GOOGLE_KEY = "AIza" + "S" * 35
JWT = "eyJ" + "a" * 10 + ".eyJ" + "b" * 10 + "." + "c" * 12
PRIVATE_KEY = (
    "-----BEGIN RSA " + "PRIVATE KEY-----\nMIIB" + "x" * 20 + "\n-----END RSA PRIVATE KEY-----"
)


@pytest.mark.parametrize(
    ("secret", "kind"),
    [
        (AWS_KEY, "aws_access_key_id"),
        (GITHUB_TOKEN, "github_token"),
        (GROQ_KEY, "groq_api_key"),
        (SK_KEY, "sk_api_key"),
        (STRIPE_KEY, "stripe_key"),
        (SLACK_TOKEN, "slack_token"),
        (GOOGLE_KEY, "google_api_key"),
        (JWT, "jwt"),
        (PRIVATE_KEY, "private_key"),
    ],
)
def test_redact_secrets_masks_known_token_formats(secret: str, kind: str) -> None:
    code = f'client = make("{secret}")\n'

    result = redact_secrets(code)

    assert secret not in result.text
    assert kind in result.kinds
    assert result.count >= 1
    assert len(result.text) == len(code)


@pytest.mark.parametrize(
    "code",
    [
        'password = "hunter2hunter2"',
        "API_KEY: 'not-a-real-value-123'",
        'config["client_secret"] = "abcdefgh"',
        "const authToken = `t0k3n-value`;",
    ],
)
def test_redact_secrets_masks_assigned_secret_values(code: str) -> None:
    result = redact_secrets(code)

    assert "assigned_secret" in result.kinds
    assert "REDACTED" in result.text


def test_redact_secrets_masks_url_credentials_and_bearer_tokens() -> None:
    code = (
        'db = "postgres://admin:' + "s3cr3tpass" + '@db.internal/app"\n'
        'h = {"Authorization": "Bearer ' + "q" * 24 + '"}\n'
    )

    result = redact_secrets(code)

    assert "s3cr3tpass" not in result.text
    assert "q" * 24 not in result.text
    assert {"url_credentials", "bearer_token"} <= set(result.kinds)
    assert "admin" in result.text


def test_redact_secrets_leaves_ordinary_code_untouched() -> None:
    code = "def add(a, b):\n    token_count = len(a)\n    return a + b\n"

    result = redact_secrets(code)

    assert result.text == code
    assert result.count == 0
    assert result.kinds == ()


def test_mask_secret_preserves_length_and_newlines() -> None:
    assert mask_secret("abc") == "RED"
    assert mask_secret("abcdefghijk") == "REDACTED***"
    assert mask_secret("abcd\nefghijkl") == "REDA\nCTED****"


@given(st.text())
def test_redaction_preserves_length_and_line_breaks(text: str) -> None:
    result = redact_secrets(text)

    assert len(result.text) == len(text)
    assert [i for i, c in enumerate(result.text) if c == "\n"] == [
        i for i, c in enumerate(text) if c == "\n"
    ]


LIMITS = InputLimits(max_bytes=20, max_lines=3)


def test_enforce_limits_accepts_code_within_limits() -> None:
    enforce_limits("a = 1\nb = 2\n", LIMITS)


def test_enforce_limits_rejects_too_many_bytes() -> None:
    with pytest.raises(InputTooLargeError, match="bytes"):
        enforce_limits("é" * 11, LIMITS)


def test_enforce_limits_rejects_too_many_lines() -> None:
    with pytest.raises(InputTooLargeError, match="lines") as caught:
        enforce_limits("a\nb\nc\nd", LIMITS)

    assert caught.value.extensions == {"limit": 3, "unit": "lines"}


def _size_limited_app(max_bytes: int) -> FastAPI:
    app = FastAPI()
    register_error_handlers(app)
    app.add_middleware(RequestSizeLimitMiddleware, max_bytes=max_bytes)

    @app.post("/echo")
    async def echo(request: Request) -> int:
        return len(await request.body())

    return app


@pytest.fixture
async def client() -> AsyncIterator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(app=_size_limited_app(10), raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as http:
        yield http


async def test_request_size_limit_rejects_declared_large_body(client: httpx.AsyncClient) -> None:
    response = await client.post("/echo", content=b"x" * 11)

    assert response.status_code == 413
    assert response.json()["type"] == "/problems/input-too-large"


async def test_request_size_limit_rejects_streamed_large_body(client: httpx.AsyncClient) -> None:
    async def chunks() -> AsyncIterator[bytes]:
        for _ in range(3):
            yield b"xxxxx"

    response = await client.post("/echo", content=chunks())

    assert response.status_code == 413


async def test_request_size_limit_allows_small_body(client: httpx.AsyncClient) -> None:
    response = await client.post("/echo", content=b"x" * 10)

    assert response.status_code == 200
    assert response.json() == 10
