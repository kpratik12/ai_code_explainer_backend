"""Contract: the committed openapi.json matches the app, and the API documents its errors."""

import json
from pathlib import Path

import pytest

from app.scripts import export_openapi

SPEC = json.loads(export_openapi.render_openapi())
API_OPERATIONS = [
    (path, method, operation)
    for path, methods in SPEC["paths"].items()
    if path.startswith("/api/v1/")
    for method, operation in methods.items()
]


def test_committed_openapi_is_up_to_date() -> None:
    assert export_openapi.main(["--check"]) == export_openapi.EXIT_OK


def test_check_reports_stale_file_and_export_rewrites_it(tmp_path: Path) -> None:
    target = tmp_path / "openapi.json"
    target.write_text("{}", encoding="utf-8")

    stale = export_openapi.main(["--check", "--output", str(target)])
    written = export_openapi.main(["--output", str(target)])

    assert stale == export_openapi.EXIT_STALE
    assert written == export_openapi.EXIT_OK
    assert export_openapi.main(["--check", "--output", str(target)]) == export_openapi.EXIT_OK


def test_expected_endpoints_exist() -> None:
    operations = {(path, method) for path, method, _ in API_OPERATIONS}

    assert operations == {
        ("/api/v1/explanations", "post"),
        ("/api/v1/explanations", "get"),
        ("/api/v1/explanations/{explanation_id}", "get"),
        ("/api/v1/explanations/{explanation_id}/feedback", "post"),
        ("/api/v1/explanations/{explanation_id}/optimize", "post"),
        ("/api/v1/models", "get"),
        ("/api/v1/analyze", "post"),
    }


@pytest.mark.parametrize(("path", "method", "operation"), API_OPERATIONS)
def test_every_api_operation_documents_rate_limit_and_validation_errors(
    path: str, method: str, operation: dict[str, object]
) -> None:
    responses = operation["responses"]
    takes_input = "parameters" in operation or "requestBody" in operation

    assert isinstance(responses, dict)
    assert "429" in responses, f"{method.upper()} {path}"
    assert "application/problem+json" in responses["429"]["content"]
    if takes_input:
        assert "422" in responses, f"{method.upper()} {path}"


def test_explanation_meta_reports_answering_and_requested_model() -> None:
    meta = SPEC["components"]["schemas"]["ExplanationMetaSchema"]

    assert {"model", "requested_model", "fallback_used"} <= set(meta["required"])


def test_explain_request_accepts_only_known_fields() -> None:
    request = SPEC["components"]["schemas"]["ExplainRequest"]

    assert set(request["properties"]) == {"code", "language", "model"}
    assert request["additionalProperties"] is False
