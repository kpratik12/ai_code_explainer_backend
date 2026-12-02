import pytest

from app.analysis import analyzer_for
from app.analysis.detect import detect_language
from app.analysis.js_analyzer import JavaScriptAnalyzer
from app.analysis.python_analyzer import PythonAnalyzer
from app.analysis.vocabulary import language_vocabulary
from tests.fixtures import read_fixture


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        (read_fixture("python/functions_and_classes.py"), "python"),
        (read_fixture("python/control_flow.py"), "python"),
        (read_fixture("javascript/module.js"), "javascript"),
        (read_fixture("javascript/async_and_errors.js"), "javascript"),
        ("def f(x):\n    return x * 2\n", "python"),
        ("const f = (x) => x * 2;\n", "javascript"),
        ("let total = 0;\nfor (let i = 0; i < 3; i++) { total += i; }\n", "javascript"),
        ("import os\nprint(os.getcwd())\n", "python"),
    ],
)
def test_detect_language_recognises_snippets(code: str, expected: str) -> None:
    assert detect_language(code).language == expected


@pytest.mark.parametrize("code", ["", "x", "1 + 2"])
def test_detect_language_returns_none_when_ambiguous(code: str) -> None:
    assert detect_language(code).language is None


def test_analyzer_for_returns_language_analyzer() -> None:
    assert isinstance(analyzer_for("python"), PythonAnalyzer)
    assert isinstance(analyzer_for("javascript"), JavaScriptAnalyzer)


def test_language_vocabulary_contains_builtins_and_keywords() -> None:
    assert {"len", "print", "for", "self"} <= language_vocabulary("python")
    assert {"console", "Math", "const", "await"} <= language_vocabulary("javascript")
