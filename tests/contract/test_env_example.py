"""Contract: every backend setting is documented in .env.example."""

from app.core.config import BACKEND_ROOT, Settings

ENV_EXAMPLE = BACKEND_ROOT / ".env.example"


def _documented_names() -> set[str]:
    names: set[str] = set()
    for line in ENV_EXAMPLE.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if stripped and not stripped.startswith("#") and "=" in stripped:
            names.add(stripped.split("=", 1)[0])
    return names


def test_every_setting_is_in_env_example() -> None:
    expected = {name.upper() for name in Settings.model_fields}

    assert expected - _documented_names() == set()


def test_env_example_holds_no_real_groq_key() -> None:
    assert "gsk_" not in ENV_EXAMPLE.read_text(encoding="utf-8")
