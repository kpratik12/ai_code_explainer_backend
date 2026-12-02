"""Pure code analysis: AST segments, symbols and language detection."""

from app.analysis.base import Analyzer, Language
from app.analysis.js_analyzer import JavaScriptAnalyzer
from app.analysis.python_analyzer import PythonAnalyzer


def analyzer_for(language: Language) -> Analyzer:
    """Return the analyzer for `language`."""
    if language == "python":
        return PythonAnalyzer()
    return JavaScriptAnalyzer()
