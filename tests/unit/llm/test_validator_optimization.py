"""validate_optimization: the suggested code is parsed (never run) and checked against the AST."""

import json

import pytest

from app.analysis.js_analyzer import JavaScriptAnalyzer
from app.analysis.python_analyzer import PythonAnalyzer
from app.llm.validator import MAX_CHANGES, CodeLimits, validate_optimization

CODE = "def total(values):\n    result = sum(values)\n    return result\n"
ANALYSIS = PythonAnalyzer().analyze(CODE)
OPTIMIZED = "def total(values):\n    return sum(values)\n"
CHANGE = "`total` returns the `sum` of `values` directly instead of storing `result` first."
LIMITS = CodeLimits(max_bytes=20_480, max_lines=400)


def _content(
    optimized_code: str = OPTIMIZED,
    changes: list[str] | None = None,
    confidence: str = "high",
    assumptions: list[str] | None = None,
) -> str:
    return json.dumps(
        {
            "optimized_code": optimized_code,
            "changes": [CHANGE] if changes is None else changes,
            "confidence": confidence,
            "assumptions": assumptions or [],
        }
    )


def test_validator_accepts_parsing_code_that_keeps_definitions() -> None:
    report = validate_optimization(_content(), CODE, ANALYSIS, LIMITS)

    assert report.ok
    assert report.output is not None
    assert report.output.optimized_code == OPTIMIZED


def test_validator_accepts_unchanged_code_with_no_changes() -> None:
    report = validate_optimization(_content(CODE + "\n", changes=[]), CODE, ANALYSIS, LIMITS)

    assert report.ok


@pytest.mark.parametrize("content", ["not json", "{}", '{"optimized_code": 1}', ""])
def test_validator_rejects_schema_violations(content: str) -> None:
    report = validate_optimization(content, CODE, ANALYSIS, LIMITS)

    assert report.output is None
    assert "schema" in report.errors[0]


def test_validator_rejects_code_with_syntax_errors() -> None:
    broken = "def total(values)\n    return sum(values)\n"

    report = validate_optimization(_content(broken), CODE, ANALYSIS, LIMITS)

    assert not report.ok
    assert report.errors == ("optimized_code is not valid python: it has syntax errors.",)


def test_validator_rejects_code_that_drops_a_definition() -> None:
    renamed = "def add_all(values):\n    return sum(values)\n"

    report = validate_optimization(_content(renamed), CODE, ANALYSIS, LIMITS)

    assert not report.ok
    assert "no longer defines total" in report.errors[0]


@pytest.mark.parametrize("optimized_code", ["", "   \n"])
def test_validator_rejects_empty_code(optimized_code: str) -> None:
    report = validate_optimization(_content(optimized_code), CODE, ANALYSIS, LIMITS)

    assert report.errors == ("optimized_code is empty.",)


def test_validator_rejects_code_over_the_limits_before_parsing() -> None:
    limits = CodeLimits(max_bytes=20_480, max_lines=1)

    report = validate_optimization(_content(), CODE, ANALYSIS, limits)

    assert "longer than 1 lines" in report.errors[0]


def test_validator_rejects_changes_that_mention_unknown_identifiers() -> None:
    change = "`total` now uses `numpy` for speed."

    report = validate_optimization(_content(changes=[change]), CODE, ANALYSIS, LIMITS)

    assert report.errors == ("Change 1 mentions 'numpy', which is not in either version.",)


def test_validator_allows_identifiers_that_only_the_new_code_defines() -> None:
    optimized = (
        "def _sum_all(values):\n    return sum(values)\n\n"
        "def total(values):\n    return _sum_all(values)\n"
    )
    change = "`total` delegates to a new helper `_sum_all`."

    report = validate_optimization(_content(optimized, [change]), CODE, ANALYSIS, LIMITS)

    assert report.ok


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        (["`total` changed on line 2."], "Change 1 mentions a line number."),
        ([""], "Change 1 is empty."),
        (["x" * 301], "Change 1 is longer than 300 characters."),
        ([CHANGE] * (MAX_CHANGES + 1), f"List at most {MAX_CHANGES} changes."),
        ([], "optimized_code differs from the code, so list what changed."),
    ],
)
def test_validator_rejects_bad_change_lists(changes: list[str], expected: str) -> None:
    report = validate_optimization(_content(changes=changes), CODE, ANALYSIS, LIMITS)

    assert expected in report.errors


def test_validator_rejects_claimed_changes_when_code_is_identical() -> None:
    report = validate_optimization(_content(CODE), CODE, ANALYSIS, LIMITS)

    assert report.errors == ("optimized_code is identical to the code, so changes must be empty.",)


def test_validator_rejects_too_many_assumptions() -> None:
    content = _content(assumptions=["An assumption."] * 6)

    report = validate_optimization(content, CODE, ANALYSIS, LIMITS)

    assert "List at most 5 assumptions." in report.errors


def test_validator_checks_javascript_in_javascript() -> None:
    code = "function add(a, b) {\n  const sum = a + b;\n  return sum;\n}\n"
    optimized = "function add(a, b) {\n  return a + b;\n}\n"
    change = "`add` returns `a` plus `b` directly instead of storing `sum`."

    report = validate_optimization(
        _content(optimized, [change]), code, JavaScriptAnalyzer().analyze(code), LIMITS
    )

    assert report.ok
