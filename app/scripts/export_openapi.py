"""Export the OpenAPI spec for frontend codegen.

Usage: `uv run python -m app.scripts.export_openapi [--output PATH] [--check]`.
`--check` exits non-zero if the file on disk is out of date (for CI).
"""

import argparse
import json
from collections.abc import Sequence
from pathlib import Path

import structlog

from app.core.config import BACKEND_ROOT, Settings
from app.main import create_app

log = structlog.get_logger(__name__)

DEFAULT_OUTPUT = BACKEND_ROOT / "openapi.json"
EXIT_OK = 0
EXIT_STALE = 1


def render_openapi() -> str:
    """The OpenAPI document as stable, pretty-printed JSON (independent of the environment)."""
    spec = create_app(Settings.model_construct()).openapi()
    return json.dumps(spec, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    """Write (or verify) the spec file."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args(argv)
    rendered = render_openapi()
    output: Path = args.output
    if args.check:
        current = output.read_text(encoding="utf-8") if output.exists() else ""
        if current != rendered:
            log.error("openapi.stale", path=str(output))
            return EXIT_STALE
        return EXIT_OK
    output.write_text(rendered, encoding="utf-8")
    log.info("openapi.exported", path=str(output))
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
