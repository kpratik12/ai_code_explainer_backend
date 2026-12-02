"""JavaScript analyzer built on tree-sitter (parse only, never execute).

PURE module: no I/O, no DB, no network, no logging.
"""

from dataclasses import dataclass

import tree_sitter_javascript
from tree_sitter import Language as TreeSitterLanguage
from tree_sitter import Node, Parser

from app.analysis.base import (
    MAX_SYNTAX_ERRORS,
    AnalysisBuilder,
    ByteColumnMapper,
    CodeAnalysis,
    Language,
    SegmentDraft,
    SegmentKind,
    SymbolKind,
    SyntaxIssue,
    clip_name,
    failed_analysis,
    normalize_newlines,
)

_JAVASCRIPT = TreeSitterLanguage(tree_sitter_javascript.language())

_SIMPLE_KINDS: dict[str, SegmentKind] = {
    "import_statement": "import",
    "function_declaration": "function",
    "generator_function_declaration": "function",
    "class_declaration": "class",
    "method_definition": "method",
    "for_statement": "loop",
    "for_in_statement": "loop",
    "while_statement": "loop",
    "do_statement": "loop",
    "if_statement": "conditional",
    "switch_statement": "conditional",
    "try_statement": "try",
    "return_statement": "return",
}
_DECLARATIONS = frozenset({"lexical_declaration", "variable_declaration"})
_FUNCTION_VALUES = frozenset(
    {"arrow_function", "function_expression", "function", "generator_function"}
)
_ASSIGNMENTS = frozenset({"assignment_expression", "augmented_assignment_expression"})
_NAME_NODES = frozenset(
    {
        "identifier",
        "property_identifier",
        "shorthand_property_identifier",
        "shorthand_property_identifier_pattern",
        "private_property_identifier",
    }
)
_PATTERN_NAMES = frozenset({"identifier", "shorthand_property_identifier_pattern"})
_DOTTED_PARTS = frozenset({"identifier", "property_identifier", "this"})


@dataclass(frozen=True, slots=True)
class _Frame:
    node: Node
    parent_segment: int | None


def node_text(node: Node | None) -> str:
    """Decoded source text of a node ('' if none)."""
    if node is None or node.text is None:
        return ""
    return node.text.decode("utf-8", "replace")


def dotted_name(node: Node | None) -> str | None:
    """`a.b.c` for identifier / member-expression chains, else None."""
    if node is None:
        return None
    if node.type in _DOTTED_PARTS:
        return node_text(node)
    if node.type == "member_expression":
        target = dotted_name(node.child_by_field_name("object"))
        prop = node.child_by_field_name("property")
        if target is not None and prop is not None and prop.type in _DOTTED_PARTS:
            return f"{target}.{node_text(prop)}"
    return None


class JavaScriptAnalyzer:
    """Extracts segments and symbols from JavaScript source."""

    language: Language = "javascript"

    def __init__(self) -> None:
        self._parser = Parser(_JAVASCRIPT)

    def analyze(self, code: str) -> CodeAnalysis:
        """Analyze `code`. Never raises; parse failures become `syntax_errors`."""
        source = normalize_newlines(code)
        # "replace" keeps one character per lone surrogate, so columns stay aligned.
        tree = self._parser.parse(source.encode("utf-8", "replace"))
        root = tree.root_node
        columns = ByteColumnMapper(source)
        if root.has_error:
            return failed_analysis(self.language, source, _syntax_issues(root, columns))
        return _JavaScriptWalker(source, columns).walk(root)


def _syntax_issues(root: Node, columns: ByteColumnMapper) -> list[SyntaxIssue]:
    issues: list[SyntaxIssue] = []
    stack = [root]
    while stack and len(issues) < MAX_SYNTAX_ERRORS:
        node = stack.pop()
        if node.is_error or node.is_missing:
            row, column = node.start_point
            message = f"Missing {node.type}." if node.is_missing else "Unexpected syntax."
            issues.append(
                SyntaxIssue(line=row + 1, col=columns.char_col(row, column), message=message)
            )
            continue
        stack.extend(reversed(node.children))
    issues.sort(key=lambda issue: (issue.line, issue.col))
    return issues or [SyntaxIssue(line=1, col=0, message="Unexpected syntax.")]


class _JavaScriptWalker:
    def __init__(self, source: str, columns: ByteColumnMapper) -> None:
        self._source = source
        self._columns = columns
        self._builder = AnalysisBuilder(language="javascript")

    def walk(self, root: Node) -> CodeAnalysis:
        # Iterative traversal: deeply nested code must not hit the recursion limit.
        stack = [_Frame(child, None) for child in reversed(root.children)]
        while stack:
            frame = stack.pop()
            self._collect_symbols(frame.node)
            segment_index = self._maybe_segment(frame)
            parent = segment_index if segment_index is not None else frame.parent_segment
            stack.extend(_Frame(child, parent) for child in reversed(frame.node.children))
        return self._builder.build(self._source)

    def _maybe_segment(self, frame: _Frame) -> int | None:
        classified = _classify(frame.node)
        if classified is None:
            return None
        kind, name = classified
        node = frame.node
        (start_row, start_byte), (end_row, end_byte) = node.start_point, node.end_point
        return self._builder.add_segment(
            SegmentDraft(
                kind=kind,
                name=clip_name(name),
                start_line=start_row + 1,
                start_col=self._columns.char_col(start_row, start_byte),
                end_line=end_row + 1,
                end_col=self._columns.char_col(end_row, end_byte),
                parent=frame.parent_segment,
            )
        )

    def _collect_symbols(self, node: Node) -> None:
        builder = self._builder
        line = node.start_point[0] + 1
        match node.type:
            case t if t in _NAME_NODES:
                builder.names.add(node_text(node))
            case "function_declaration" | "generator_function_declaration" | "method_definition":
                self._define_field(node, "name", "function", line)
            case "class_declaration":
                self._define_field(node, "name", "class", line)
            case "variable_declarator":
                value = node.child_by_field_name("value")
                kind: SymbolKind = (
                    "function"
                    if value is not None and value.type in _FUNCTION_VALUES
                    else "variable"
                )
                self._define_pattern(node.child_by_field_name("name"), kind, line)
            case "formal_parameters":
                self._define_pattern(node, "parameter", line)
            case "arrow_function":
                self._define_pattern(node.child_by_field_name("parameter"), "parameter", line)
            case "import_clause":
                self._define_pattern(node, "import", line)
            case "for_in_statement":
                self._define_pattern(node.child_by_field_name("left"), "variable", line)
            case "call_expression" | "new_expression":
                field = "function" if node.type == "call_expression" else "constructor"
                name = dotted_name(node.child_by_field_name(field))
                if name is not None:
                    builder.calls.add(name)
            case _:
                pass

    def _define_field(self, node: Node, field: str, kind: SymbolKind, line: int) -> None:
        name_node = node.child_by_field_name(field)
        if name_node is not None:
            self._builder.define(node_text(name_node), kind, line)

    def _define_pattern(self, node: Node | None, kind: SymbolKind, line: int) -> None:
        if node is None:
            return
        stack = [node]
        while stack:
            current = stack.pop()
            if current.type in _PATTERN_NAMES:
                self._builder.define(node_text(current), kind, line)
            elif current.type != "property_identifier":
                stack.extend(current.children)


def _classify(node: Node) -> tuple[SegmentKind, str | None] | None:
    kind = _SIMPLE_KINDS.get(node.type)
    if kind is not None:
        return kind, _simple_name(node)
    if node.type in _DECLARATIONS:
        return _classify_declaration(node)
    if node.type == "expression_statement" and node.named_child_count > 0:
        return _classify_expression(node.named_children[0])
    return None


def _simple_name(node: Node) -> str | None:
    if node.type == "import_statement":
        source = node.child_by_field_name("source")
        return node_text(source).strip("'\"`") if source is not None else None
    name_node = node.child_by_field_name("name")
    return node_text(name_node) if name_node is not None else None


def _classify_declaration(node: Node) -> tuple[SegmentKind, str | None]:
    declarators = [child for child in node.named_children if child.type == "variable_declarator"]
    if not declarators:
        return "assignment", None
    first = declarators[0]
    name_node = first.child_by_field_name("name")
    name = (
        node_text(name_node) if name_node is not None and name_node.type == "identifier" else None
    )
    value = first.child_by_field_name("value")
    if len(declarators) == 1 and value is not None and value.type in _FUNCTION_VALUES:
        return "function", name
    return "assignment", name


def _classify_expression(expression: Node) -> tuple[SegmentKind, str | None] | None:
    if expression.type in _ASSIGNMENTS:
        return "assignment", dotted_name(expression.child_by_field_name("left"))
    call = expression
    if expression.type == "await_expression" and expression.named_child_count > 0:
        call = expression.named_children[0]
    if call.type == "call_expression":
        return "call", dotted_name(call.child_by_field_name("function"))
    return None
