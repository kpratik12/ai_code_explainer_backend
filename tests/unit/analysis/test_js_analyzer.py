import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from app.analysis.base import CodeAnalysis
from app.analysis.js_analyzer import JavaScriptAnalyzer
from tests.fixtures import read_fixture

ANALYZER = JavaScriptAnalyzer()


def _outline(analysis: CodeAnalysis) -> list[tuple[str, str, str | None, int, int]]:
    return [(seg.id, seg.kind, seg.name, seg.start_line, seg.end_line) for seg in analysis.segments]


def test_javascript_module_segments() -> None:
    analysis = ANALYZER.analyze(read_fixture("javascript/module.js"))

    assert _outline(analysis) == [
        ("seg_1", "import", "fs/promises", 1, 1),
        ("seg_2", "class", "Counter", 3, 12),
        ("seg_3", "method", "constructor", 4, 6),
        ("seg_4", "assignment", "this.count", 5, 5),
        ("seg_5", "method", "increment", 8, 11),
        ("seg_6", "assignment", "this.count", 9, 9),
        ("seg_7", "return", None, 10, 10),
        ("seg_8", "function", "double", 14, 14),
        ("seg_9", "function", "sum", 16, 24),
        ("seg_10", "assignment", "total", 17, 17),
        ("seg_11", "loop", None, 18, 22),
        ("seg_12", "conditional", None, 19, 21),
        ("seg_13", "assignment", "total", 20, 20),
        ("seg_14", "return", None, 23, 23),
        ("seg_15", "call", "console.log", 26, 26),
    ]
    assert analysis.is_valid
    assert analysis.line_count == 26


def test_javascript_async_and_errors_segments() -> None:
    analysis = ANALYZER.analyze(read_fixture("javascript/async_and_errors.js"))

    assert _outline(analysis) == [
        ("seg_1", "function", "load", 1, 9),
        ("seg_2", "try", None, 2, 8),
        ("seg_3", "assignment", "response", 3, 3),
        ("seg_4", "return", None, 4, 4),
        ("seg_5", "call", "console.error", 6, 6),
        ("seg_6", "loop", None, 11, 13),
        ("seg_7", "call", "queue.pop", 12, 12),
        ("seg_8", "conditional", None, 15, 19),
        ("seg_9", "call", "run", 17, 17),
    ]


def test_javascript_segments_link_to_parents() -> None:
    analysis = ANALYZER.analyze(read_fixture("javascript/module.js"))
    parents = {seg.id: seg.parent_id for seg in analysis.segments}

    assert parents["seg_2"] is None
    assert parents["seg_3"] == "seg_2"
    assert parents["seg_13"] == "seg_12"


def test_javascript_symbols() -> None:
    symbols = ANALYZER.analyze(read_fixture("javascript/module.js")).symbols
    definitions = {(sym.name, sym.kind) for sym in symbols.definitions}

    assert {
        ("readFile", "import"),
        ("Counter", "class"),
        ("increment", "function"),
        ("double", "function"),
        ("n", "parameter"),
        ("start", "parameter"),
        ("total", "variable"),
        ("value", "variable"),
    } <= definitions
    assert {"console.log", "sum"} <= set(symbols.calls)
    assert {"count", "log", "readFile"} <= set(symbols.names)


def test_javascript_destructuring_and_new_expressions() -> None:
    analysis = ANALYZER.analyze(
        "const { a, b: c } = obj;\nconst [d] = list;\nconst m = new Map();\n"
        "const f = x => x;\nimport * as ns from 'lib';\n"
    )
    definitions = {(sym.name, sym.kind) for sym in analysis.symbols.definitions}

    assert {("a", "variable"), ("c", "variable"), ("d", "variable"), ("x", "parameter")} <= (
        definitions
    )
    assert ("ns", "import") in definitions
    assert "Map" in analysis.symbols.calls
    assert analysis.segments[2].name == "m"


def test_javascript_columns_are_characters_not_bytes() -> None:
    analysis = ANALYZER.analyze('const s = "héllo"; let y = 1;\n')

    second = analysis.segments[1]
    assert (second.name, second.start_col, second.end_col) == ("y", 19, 29)


@pytest.mark.parametrize(
    ("code", "line"),
    [("function (\n", 1), ("const a = 1;\nlet = = ;\n", 2), ("if (x) {\n", 1)],
)
def test_javascript_syntax_errors_are_reported_not_raised(code: str, line: int) -> None:
    analysis = ANALYZER.analyze(code)

    assert not analysis.is_valid
    assert analysis.segments == []
    assert analysis.syntax_errors[0].line == line


def test_javascript_lone_surrogate_does_not_raise() -> None:
    analysis = ANALYZER.analyze("const s = '\ud800';")

    assert analysis.is_valid


@settings(max_examples=200, deadline=None)
@given(st.text())
def test_javascript_analyzer_never_raises_on_random_text(code: str) -> None:
    ANALYZER.analyze(code)


@settings(max_examples=50, deadline=None)
@given(st.lists(st.sampled_from(["if (x) {", "}", "let y = 1;", "for (;;) {", "f(", "=>"])))
def test_javascript_analyzer_never_raises_on_code_like_text(lines: list[str]) -> None:
    ANALYZER.analyze("\n".join(lines))
