"""Heuristic language detection for Python vs JavaScript.

PURE module. Combines cheap textual signals with "does it parse cleanly" signals.
"""

import re
from dataclasses import dataclass

from app.analysis.base import Language
from app.analysis.js_analyzer import JavaScriptAnalyzer
from app.analysis.python_analyzer import PythonAnalyzer

PARSE_BONUS = 3
MIN_MARGIN = 1

_PYTHON_SIGNALS = tuple(
    re.compile(pattern, re.MULTILINE)
    for pattern in (
        r"^\s*def\s+\w+\s*\(.*\)\s*(->.*)?:\s*$",
        r"^\s*class\s+\w+.*:\s*$",
        r"^\s*(if|elif|while|for|with|try|except|else|finally)\b.*:\s*$",
        r"^\s*from\s+[\w.]+\s+import\s+",
        r"^\s*import\s+[\w.]+\s*$",
        r"\bself\b",
        r"\b(None|True|False)\b",
        r"^\s*print\(",
        r"^\s*#",
    )
)
_JAVASCRIPT_SIGNALS = tuple(
    re.compile(pattern, re.MULTILINE)
    for pattern in (
        r"\b(const|let|var)\s+[\w$\[{]",
        r"\bfunction\b",
        r"=>",
        r";\s*$",
        r"===|!==",
        r"\bconsole\.\w+",
        r"^\s*import\s+.*\s+from\s+['\"]",
        r"\brequire\(",
        r"\b(null|undefined)\b",
        r"[{}]\s*$",
        r"^\s*//",
    )
)


@dataclass(frozen=True, slots=True)
class Detection:
    """Detection outcome. `language` is None when the evidence is too close to call."""

    language: Language | None
    python_score: int
    javascript_score: int


def detect_language(code: str) -> Detection:
    """Guess whether `code` is Python or JavaScript."""
    python_score = sum(1 for signal in _PYTHON_SIGNALS if signal.search(code))
    javascript_score = sum(1 for signal in _JAVASCRIPT_SIGNALS if signal.search(code))
    if PythonAnalyzer().analyze(code).is_valid:
        python_score += PARSE_BONUS
    if JavaScriptAnalyzer().analyze(code).is_valid:
        javascript_score += PARSE_BONUS

    language: Language | None = None
    if python_score - javascript_score >= MIN_MARGIN:
        language = "python"
    elif javascript_score - python_score >= MIN_MARGIN:
        language = "javascript"
    return Detection(
        language=language, python_score=python_score, javascript_score=javascript_score
    )
