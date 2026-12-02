"""Language keywords and builtins: names an explanation may mention without defining them.

PURE module. Kept separate from `base.py` because the JavaScript list is long.
"""

import builtins
import keyword

from app.analysis.base import Language

_PYTHON_VOCABULARY = frozenset(dir(builtins)) | frozenset(keyword.kwlist) | {"self", "cls"}

_JAVASCRIPT_KEYWORDS = frozenset(
    [
        "async",
        "await",
        "break",
        "case",
        "catch",
        "class",
        "const",
        "continue",
        "debugger",
        "default",
        "delete",
        "do",
        "else",
        "export",
        "extends",
        "false",
        "finally",
        "for",
        "from",
        "function",
        "get",
        "if",
        "import",
        "in",
        "instanceof",
        "let",
        "new",
        "null",
        "of",
        "return",
        "set",
        "static",
        "super",
        "switch",
        "this",
        "throw",
        "true",
        "try",
        "typeof",
        "undefined",
        "var",
        "void",
        "while",
        "yield",
    ]
)

_JAVASCRIPT_BUILTINS = frozenset(
    [
        "Array",
        "ArrayBuffer",
        "BigInt",
        "Boolean",
        "console",
        "Date",
        "Error",
        "EvalError",
        "Infinity",
        "Intl",
        "JSON",
        "Map",
        "Math",
        "NaN",
        "Number",
        "Object",
        "Promise",
        "Proxy",
        "RangeError",
        "ReferenceError",
        "Reflect",
        "RegExp",
        "Set",
        "String",
        "Symbol",
        "SyntaxError",
        "TypeError",
        "URIError",
        "WeakMap",
        "WeakSet",
        "globalThis",
        "isFinite",
        "isNaN",
        "parseFloat",
        "parseInt",
        "encodeURIComponent",
        "decodeURIComponent",
        "encodeURI",
        "decodeURI",
        "setTimeout",
        "clearTimeout",
        "setInterval",
        "clearInterval",
        "queueMicrotask",
        "structuredClone",
        "fetch",
        "window",
        "document",
        "module",
        "exports",
        "require",
        "process",
        "arguments",
        "length",
        "prototype",
        "constructor",
    ]
)

_JAVASCRIPT_VOCABULARY = _JAVASCRIPT_KEYWORDS | _JAVASCRIPT_BUILTINS


def language_vocabulary(language: Language) -> frozenset[str]:
    """Keywords and builtins for `language`."""
    return _PYTHON_VOCABULARY if language == "python" else _JAVASCRIPT_VOCABULARY
