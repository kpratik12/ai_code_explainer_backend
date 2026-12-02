"""Builders for ORM rows used by integration tests (synthetic data only)."""

from datetime import datetime

from app.core.ids import new_id
from app.db.models import Explanation, Snippet


def make_snippet(now: datetime, *, session_id: str | None = "session-test-0001") -> Snippet:
    """A small redacted Python snippet row."""
    return Snippet(
        id=new_id("snp", now),
        session_id=session_id,
        language="python",
        code="def add(a, b):\n    return a + b\n",
        code_sha256="0" * 64,
        line_count=2,
        redaction_count=0,
        created_at=now,
    )


def make_explanation(
    snippet: Snippet, now: datetime, *, cache_key: str | None = None, model: str = "model-a"
) -> Explanation:
    """An `ok` explanation row for `snippet`."""
    return Explanation(
        id=new_id("exp", now),
        snippet_id=snippet.id,
        cache_key=cache_key,
        status="ok",
        model=model,
        requested_model=model,
        fallback_used=False,
        cached=False,
        prompt_version="explain.v1",
        confidence="high",
        degraded_reason=None,
        explanation_json={"sentences": [], "assumptions": []},
        analysis_json={"language": "python"},
        input_tokens=10,
        output_tokens=5,
        latency_ms=12,
        created_at=now,
    )
