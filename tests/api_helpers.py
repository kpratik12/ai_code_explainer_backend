"""Helpers for API tests: an app wired to a temp SQLite file, the test registry and fakes."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

import httpx

from app.core.config import Settings
from app.llm.adapters.fake import FakeProvider
from app.main import create_app
from tests.conftest import FakeClock, make_settings
from tests.fixtures import FIXTURES_DIR

RECORDINGS_DIR = Path(__file__).parent / "recordings"
TEST_MODELS = FIXTURES_DIR / "models.test.yaml"
SESSION = "session-abcdef01"
CODE = "def total(values):\n    result = sum(values)\n    return result\n"


def recording(name: str) -> FakeProvider:
    """A FakeProvider replaying `tests/recordings/<name>.json`."""
    return FakeProvider.from_recording(RECORDINGS_DIR / f"{name}.json")


def api_settings(database_url: str, **overrides: object) -> Settings:
    """Settings for API tests: test registry, no backoff delay, generous limits."""
    defaults: dict[str, object] = {
        "database_url": database_url,
        "models_config_path": TEST_MODELS,
        "llm_backoff_base_s": 0.0,
        "rate_limit_explain_per_minute": 1000,
        "rate_limit_analyze_per_minute": 1000,
        "rate_limit_feedback_per_minute": 1000,
        "rate_limit_global_per_minute": 1000,
    }
    defaults.update(overrides)
    return make_settings(**defaults)


@asynccontextmanager
async def api_client(
    settings: Settings, provider: FakeProvider | None, clock: FakeClock | None = None
) -> AsyncIterator[httpx.AsyncClient]:
    """Run the app (lifespan included) and yield an in-process client."""
    app = create_app(settings, llm_provider=provider, clock=clock or FakeClock())
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            yield client


async def explain(
    client: httpx.AsyncClient, code: str = CODE, *, session: str = SESSION, **fields: object
) -> httpx.Response:
    """POST /api/v1/explanations with a session header."""
    payload: dict[str, object] = {"code": code, "language": "python", **fields}
    return await client.post(
        "/api/v1/explanations", json=payload, headers={"X-Session-Id": session}
    )
