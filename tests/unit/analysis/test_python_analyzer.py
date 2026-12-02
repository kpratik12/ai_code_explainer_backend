import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from app.analysis.base import CodeAnalysis
from app.analysis.python_analyzer import PythonAnalyzer
from tests.fixtures import read_fixture

ANALYZER = PythonAnalyzer()


def _outline(analysis: CodeAnalysis) -> list[tuple[str, str, str | None, int, int]]:
    return [(seg.id, seg.kind, seg.name, seg.start_line, seg.end_line) for seg in analysis.segments]


def test_python_functions_and_classes_segments() -> None:
    analysis = ANALYZER.analyze(read_fixture("python/functions_and_classes.py"))

    assert _outline(analysis) == [
        ("seg_1", "import", "os", 1, 1),
        ("seg_2", "import", "dd", 2, 2),
        ("seg_3", "class", "Stack", 5, 10),
        ("seg_4", "method", "__init__", 6, 7),
        ("seg_5", "assignment", "self.items", 7, 7),
        ("seg_6", "method", "push", 9, 10),
        ("seg_7", "call", "self.items.append", 10, 10),
        ("seg_8", "function", "total", 13, 18),
        ("seg_9", "assignment", "result", 14, 14),
        ("seg_10", "loop", None, 15, 17),
        ("seg_11", "conditional", None, 16, 17),
        ("seg_12", "assignment", "result", 17, 17),
        ("seg_13", "return", None, 18, 18),
        ("seg_14", "call", "print", 21, 21),
    ]
    assert analysis.is_valid
    assert analysis.line_count == 21


def test_python_control_flow_segments() -> None:
    analysis = ANALYZER.analyze(read_fixture("python/control_flow.py"))

    assert _outline(analysis) == [
        ("seg_1", "function", "fetch_all", 1, 12),
        ("seg_2", "assignment", "results", 2, 2),
        ("seg_3", "with", None, 3, 9),
        ("seg_4", "loop", None, 4, 9),
        ("seg_5", "try", None, 5, 8),
        ("seg_6", "assignment", "response", 6, 6),
        ("seg_7", "call", "results.append", 9, 9),
        ("seg_8", "loop", None, 10, 11),
        ("seg_9", "return", None, 12, 12),
    ]


def test_python_segments_link_to_parents() -> None:
    analysis = ANALYZER.analyze(read_fixture("python/functions_and_classes.py"))
    parents = {seg.id: seg.parent_id for seg in analysis.segments}

    assert parents["seg_3"] is None
    assert parents["seg_4"] == "seg_3"
    assert parents["seg_7"] == "seg_6"
    assert parents["seg_12"] == "seg_11"


def test_python_symbols() -> None:
    symbols = ANALYZER.analyze(read_fixture("python/functions_and_classes.py")).symbols
    definitions = {(sym.name, sym.kind) for sym in symbols.definitions}

    assert {
        ("os", "import"),
        ("dd", "import"),
        ("Stack", "class"),
        ("push", "function"),
        ("item", "parameter"),
        ("result", "variable"),
    } <= definitions
    assert {"self.items.append", "print", "total"} <= set(symbols.calls)
    assert {"append", "items", "defaultdict", "collections"} <= set(symbols.names)


def test_python_segment_ids_are_deterministic() -> None:
    code = read_fixture("python/control_flow.py")

    assert ANALYZER.analyze(code) == ANALYZER.analyze(code)


def test_python_columns_are_characters_not_bytes() -> None:
    analysis = ANALYZER.analyze('x = "héllo"; y = 1\n')

    second = analysis.segments[1]
    assert (second.name, second.start_col, second.end_col) == ("y", 13, 18)


def test_python_crlf_line_endings_are_normalised() -> None:
    analysis = ANALYZER.analyze("a = 1\r\nb = 2\r\n")

    assert [seg.start_line for seg in analysis.segments] == [1, 2]


@pytest.mark.parametrize(
    ("code", "line"),
    [("def broken(:\n    pass\n", 1), ("x = 1\nif x\n", 2), ("a = '\x00'", 1)],
)
def test_python_syntax_errors_are_reported_not_raised(code: str, line: int) -> None:
    analysis = ANALYZER.analyze(code)

    assert not analysis.is_valid
    assert analysis.segments == []
    assert analysis.syntax_errors[0].line == line


def test_python_lone_surrogate_is_reported_as_syntax_error() -> None:
    analysis = ANALYZER.analyze("x = '\ud800'")

    assert not analysis.is_valid


def test_python_caps_segment_count() -> None:
    analysis = ANALYZER.analyze("x = 1\n" * 250)

    assert len(analysis.segments) == 200
    assert analysis.truncated


@settings(max_examples=200, deadline=None)
@given(st.text())
def test_python_analyzer_never_raises_on_random_text(code: str) -> None:
    ANALYZER.analyze(code)


@settings(max_examples=50, deadline=None)
@given(st.lists(st.sampled_from(["if x:", "    y = 1", "for i in z:", "def f():", "pass"])))
def test_python_analyzer_never_raises_on_code_like_text(lines: list[str]) -> None:
    ANALYZER.analyze("\n".join(lines))
