"""Python analyzer built on the standard-library `ast` module (parse only, never execute).

PURE module: no I/O, no DB, no network, no logging.
"""

import ast
from dataclasses import dataclass

from app.analysis.base import (
    AnalysisBuilder,
    ByteColumnMapper,
    CodeAnalysis,
    Language,
    SegmentDraft,
    SegmentKind,
    SyntaxIssue,
    clip_name,
    failed_analysis,
    normalize_newlines,
)

_UNPARSEABLE_MESSAGE = "Code could not be parsed."

_SIMPLE_KINDS: dict[type[ast.AST], SegmentKind] = {
    ast.ClassDef: "class",
    ast.For: "loop",
    ast.AsyncFor: "loop",
    ast.While: "loop",
    ast.If: "conditional",
    ast.Match: "conditional",
    ast.Try: "try",
    ast.TryStar: "try",
    ast.With: "with",
    ast.AsyncWith: "with",
    ast.Import: "import",
    ast.ImportFrom: "import",
    ast.Assign: "assignment",
    ast.AnnAssign: "assignment",
    ast.AugAssign: "assignment",
    ast.Return: "return",
}


@dataclass(frozen=True, slots=True)
class _Frame:
    node: ast.AST
    parent_segment: int | None
    in_class: bool


def dotted_name(node: ast.AST) -> str | None:
    """`a.b.c` for Name/Attribute chains, else None."""
    parts: list[str] = []
    current = node
    while isinstance(current, ast.Attribute):
        parts.append(current.attr)
        current = current.value
    if not isinstance(current, ast.Name):
        return None
    parts.append(current.id)
    return ".".join(reversed(parts))


class PythonAnalyzer:
    """Extracts segments and symbols from Python source."""

    language: Language = "python"

    def analyze(self, code: str) -> CodeAnalysis:
        """Analyze `code`. Never raises; parse failures become `syntax_errors`."""
        source = normalize_newlines(code)
        try:
            tree = ast.parse(source)
        except SyntaxError as exc:
            issue = SyntaxIssue(
                line=max(exc.lineno or 1, 1),
                col=max((exc.offset or 1) - 1, 0),
                message=exc.msg or _UNPARSEABLE_MESSAGE,
            )
            return failed_analysis(self.language, source, [issue])
        except (ValueError, RecursionError, MemoryError):
            issue = SyntaxIssue(line=1, col=0, message=_UNPARSEABLE_MESSAGE)
            return failed_analysis(self.language, source, [issue])
        return _PythonWalker(source).walk(tree)


class _PythonWalker:
    def __init__(self, source: str) -> None:
        self._source = source
        self._columns = ByteColumnMapper(source)
        self._builder = AnalysisBuilder(language="python")

    def walk(self, tree: ast.Module) -> CodeAnalysis:
        # Iterative traversal: deeply nested code must not hit the recursion limit.
        stack = [_Frame(node, None, in_class=False) for node in reversed(tree.body)]
        while stack:
            frame = stack.pop()
            self._collect_symbols(frame.node)
            segment_index = self._maybe_segment(frame)
            parent = segment_index if segment_index is not None else frame.parent_segment
            in_class = isinstance(frame.node, ast.ClassDef)
            children = list(ast.iter_child_nodes(frame.node))
            stack.extend(_Frame(child, parent, in_class) for child in reversed(children))
        return self._builder.build(self._source)

    def _maybe_segment(self, frame: _Frame) -> int | None:
        kind_and_name = self._classify(frame)
        if kind_and_name is None:
            return None
        kind, name = kind_and_name
        node = frame.node
        start_line = getattr(node, "lineno", 1)
        end_line = getattr(node, "end_lineno", None) or start_line
        return self._builder.add_segment(
            SegmentDraft(
                kind=kind,
                name=clip_name(name),
                start_line=start_line,
                start_col=self._columns.char_col(start_line - 1, getattr(node, "col_offset", 0)),
                end_line=end_line,
                end_col=self._columns.char_col(
                    end_line - 1, getattr(node, "end_col_offset", 0) or 0
                ),
                parent=frame.parent_segment,
            )
        )

    def _classify(self, frame: _Frame) -> tuple[SegmentKind, str | None] | None:
        node = frame.node
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            return ("method" if frame.in_class else "function"), node.name
        if isinstance(node, ast.Expr):
            call = node.value.value if isinstance(node.value, ast.Await) else node.value
            if isinstance(call, ast.Call):
                return "call", dotted_name(call.func)
            return None
        kind = _SIMPLE_KINDS.get(type(node))
        if kind is None:
            return None
        return kind, _segment_name(node)

    def _collect_symbols(self, node: ast.AST) -> None:
        builder = self._builder
        match node:
            case ast.FunctionDef() | ast.AsyncFunctionDef():
                builder.define(node.name, "function", node.lineno)
            case ast.ClassDef():
                builder.define(node.name, "class", node.lineno)
            case ast.arg():
                builder.define(node.arg, "parameter", node.lineno)
            case ast.alias():
                bound = node.asname or node.name.split(".")[0]
                builder.define(bound, "import", node.lineno)
                builder.names.update(node.name.split("."))
            case ast.Name():
                builder.names.add(node.id)
                if isinstance(node.ctx, ast.Store):
                    builder.define(node.id, "variable", node.lineno)
            case ast.Attribute():
                builder.names.add(node.attr)
            case ast.ImportFrom() if node.module:
                builder.names.update(node.module.split("."))
            case ast.keyword() if node.arg is not None:
                builder.names.add(node.arg)
            case ast.Call():
                name = dotted_name(node.func)
                if name is not None:
                    builder.calls.add(name)
            case _:
                pass


def _segment_name(node: ast.AST) -> str | None:
    match node:
        case ast.ClassDef():
            return node.name
        case ast.Import() | ast.ImportFrom():
            first = node.names[0]
            return first.asname or first.name
        case ast.Assign():
            return dotted_name(node.targets[0])
        case ast.AnnAssign() | ast.AugAssign():
            return dotted_name(node.target)
        case _:
            return None
