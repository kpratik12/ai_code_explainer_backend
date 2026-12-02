"""Code snippet fixtures (inputs only; never imported or executed)."""

from pathlib import Path

FIXTURES_DIR = Path(__file__).parent


def read_fixture(relative_path: str) -> str:
    """Return the text of `tests/fixtures/<relative_path>`."""
    return (FIXTURES_DIR / relative_path).read_text(encoding="utf-8")
