from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import dataclass
from functools import cache

from tree_sitter import Language, Node, Parser, Query, QueryCursor, Tree

from allfather.parsing import python_symbols
from allfather.parsing.python_symbols import CLASS, FUNCTION, METHOD, Symbol

PYTHON = "python"
JAVASCRIPT = "javascript"
TYPESCRIPT = "typescript"
TSX = "tsx"
GO = "go"
JAVA = "java"
RUST = "rust"

EXTENSIONS = {
    ".py": PYTHON,
    ".js": JAVASCRIPT,
    ".jsx": JAVASCRIPT,
    ".mjs": JAVASCRIPT,
    ".cjs": JAVASCRIPT,
    ".ts": TYPESCRIPT,
    ".mts": TYPESCRIPT,
    ".cts": TYPESCRIPT,
    ".tsx": TSX,
    ".go": GO,
    ".java": JAVA,
    ".rs": RUST,
}


SAMPLE_PATH = {
    PYTHON: "",
    JAVASCRIPT: "_.js",
    TYPESCRIPT: "_.ts",
    TSX: "_.tsx",
    GO: "_.go",
    JAVA: "_.java",
    RUST: "_.rs",
}

_TEST_DIRS = frozenset({"__tests__", "__mocks__", "e2e", "cypress", "testdata", "test-utils"})


def is_test_path(path: str) -> bool:
    parts = path.split("/")
    name = parts[-1].lower()
    dirs = parts[:-1]
    if (
        name.startswith("test_")
        or name.endswith("_test.py")
        or name == "conftest.py"
        or any(p in ("tests", "test", "testing") for p in dirs)
    ):
        return True
    stem = name.rsplit(".", 1)[0]
    return (
        any(stem.endswith(s) for s in (".test", ".spec", ".tests", ".specs", "_test"))
        or any(p in _TEST_DIRS for p in dirs)
        or (name.endswith(".java") and stem.endswith(("test", "tests", "it")) and "src" in dirs)
    )


def language_of(path: str) -> str | None:
    dot = path.rfind(".")
    if dot < 0 or path.endswith((".d.ts", ".min.js")):
        return None
    return EXTENSIONS.get(path[dot:].lower())


@cache
def _grammar(lang: str) -> Language:
    if lang == JAVASCRIPT:
        import tree_sitter_javascript as m

        return Language(m.language())
    if lang in (TYPESCRIPT, TSX):
        import tree_sitter_typescript as m

        return Language(m.language_typescript() if lang == TYPESCRIPT else m.language_tsx())
    if lang == GO:
        import tree_sitter_go as m

        return Language(m.language())
    if lang == JAVA:
        import tree_sitter_java as m

        return Language(m.language())
    if lang == RUST:
        import tree_sitter_rust as m

        return Language(m.language())
    raise ValueError(f"no grammar for {lang}")


_THREAD_LOCAL = threading.local()


def _parser(lang: str) -> Parser:
    parsers: dict[str, Parser] | None = getattr(_THREAD_LOCAL, "parsers", None)
    if parsers is None:
        parsers = {}
        _THREAD_LOCAL.parsers = parsers
    parser = parsers.get(lang)
    if parser is None:
        parser = Parser(_grammar(lang))
        parsers[lang] = parser
    return parser


def parse(source: bytes, lang: str) -> Tree:
    if lang == PYTHON:
        return python_symbols.parse(source)
    return _parser(lang).parse(source)


@dataclass(frozen=True, slots=True)
class Found:
    name: str
    kind: str | None
    body: Node | None
    start: Node
    end: Node
    unit: bool = True


def _text(node: Node | None) -> str | None:
    return node.text.decode("utf-8", "replace") if node is not None else None


def _field(node: Node, name: str) -> Node | None:
    return node.child_by_field_name(name)


_JS_FUNCTION_VALUES = frozenset(
    {"arrow_function", "function_expression", "function", "generator_function"}
)
_JS_STATEMENTS = frozenset({"lexical_declaration", "variable_declaration", "export_statement"})


def _statement_start(node: Node) -> Node:
    top = node
    while top.parent is not None and top.parent.type in _JS_STATEMENTS:
        top = top.parent
    return top


def _js(node: Node, parent_kind: str | None) -> Found | None:
    t = node.type
    if t in ("function_declaration", "generator_function_declaration"):
        return Found(
            _text(_field(node, "name")) or "default",
            FUNCTION,
            _field(node, "body"),
            _statement_start(node),
            node,
        )
    if t in ("class_declaration", "abstract_class_declaration", "class"):
        name = _text(_field(node, "name"))
        if name is None and t == "class":
            return None
        return Found(name or "default", CLASS, _field(node, "body"), _statement_start(node), node)
    if t in ("interface_declaration", "enum_declaration"):
        return Found(
            _text(_field(node, "name")) or "<anonymous>",
            CLASS,
            _field(node, "body"),
            _statement_start(node),
            node,
        )
    if t == "type_alias_declaration":
        return Found(
            _text(_field(node, "name")) or "<anonymous>", CLASS, None, _statement_start(node), node
        )
    if t == "method_definition":
        return Found(
            _text(_field(node, "name")) or "<anonymous>", FUNCTION, _field(node, "body"), node, node
        )
    if t in ("public_field_definition", "field_definition"):
        value = _field(node, "value")
        name = _field(node, "name") or _field(node, "property")
        if value is not None and value.type in _JS_FUNCTION_VALUES and name is not None:
            return Found(_text(name) or "<anonymous>", FUNCTION, _field(value, "body"), node, node)
        return None
    if t == "variable_declarator":
        name, value = _field(node, "name"), _field(node, "value")
        if name is None or name.type != "identifier" or value is None:
            return None
        if value.type in _JS_FUNCTION_VALUES:
            return Found(
                _text(name) or "<anonymous>",
                FUNCTION,
                _field(value, "body"),
                _statement_start(node),
                node,
            )
        if value.type == "object":
            return Found(_text(name) or "<anonymous>", None, value, node, node, unit=False)
        return None
    if t == "assignment_expression":
        left, right = _field(node, "left"), _field(node, "right")
        if (
            left is None
            or right is None
            or left.type != "member_expression"
            or right.type not in _JS_FUNCTION_VALUES
        ):
            return None
        qual = (_text(left) or "").replace(".prototype.", ".")
        for prefix in ("module.exports.", "exports."):
            if qual.startswith(prefix):
                qual = qual[len(prefix) :]
        start = (
            node.parent
            if node.parent is not None and node.parent.type == "expression_statement"
            else node
        )
        return Found(qual, FUNCTION, _field(right, "body"), start, node)
    return None


def _go_receiver(node: Node) -> str:
    receiver = _field(node, "receiver")
    if receiver is None:
        return ""
    names = [n for n in _descendants(receiver) if n.type == "type_identifier"]
    return _text(names[0]) or "" if names else ""


def _descendants(node: Node):
    stack = [node]
    while stack:
        n = stack.pop()
        yield n
        stack.extend(reversed(n.named_children))


def _go(node: Node, parent_kind: str | None) -> Found | None:
    t = node.type
    if t == "function_declaration":
        return Found(
            _text(_field(node, "name")) or "<anonymous>", FUNCTION, _field(node, "body"), node, node
        )
    if t == "method_declaration":
        name = _text(_field(node, "name")) or "<anonymous>"
        receiver = _go_receiver(node)
        return Found(
            f"{receiver}.{name}" if receiver else name, METHOD, _field(node, "body"), node, node
        )
    if t in ("type_spec", "type_alias"):
        start = (
            node.parent
            if node.parent is not None
            and node.parent.type == "type_declaration"
            and node.parent.named_child_count == 1
            else node
        )
        return Found(_text(_field(node, "name")) or "<anonymous>", CLASS, None, start, node)
    return None


_JAVA_TYPES = frozenset(
    {
        "class_declaration",
        "interface_declaration",
        "enum_declaration",
        "record_declaration",
        "annotation_type_declaration",
    }
)
_JAVA_METHODS = frozenset(
    {"method_declaration", "constructor_declaration", "compact_constructor_declaration"}
)


def _java(node: Node, parent_kind: str | None) -> Found | None:
    t = node.type
    if t in _JAVA_TYPES:
        return Found(
            _text(_field(node, "name")) or "<anonymous>", CLASS, _field(node, "body"), node, node
        )
    if t in _JAVA_METHODS:
        return Found(
            _text(_field(node, "name")) or "<anonymous>", FUNCTION, _field(node, "body"), node, node
        )
    return None


def _rust_type_name(node: Node | None) -> str:
    if node is None:
        return "<anonymous>"
    if node.type in ("generic_type", "scoped_type_identifier"):
        inner = _field(node, "type") or _field(node, "name")
        return _rust_type_name(inner)
    if node.type in ("reference_type", "pointer_type"):
        return _rust_type_name(_field(node, "type"))
    return _text(node) or "<anonymous>"


def _rust_test_module(node: Node) -> bool:
    if _text(_field(node, "name")) in ("tests", "test"):
        return True
    prev = node.prev_named_sibling
    while prev is not None and prev.type == "attribute_item":
        if "cfg(test)" in "".join((_text(prev) or "").split()):
            return True
        prev = prev.prev_named_sibling
    return False


def _rust(node: Node, parent_kind: str | None) -> Found | None:
    t = node.type
    if t == "function_item":
        return Found(
            _text(_field(node, "name")) or "<anonymous>", FUNCTION, _field(node, "body"), node, node
        )
    if t in ("struct_item", "enum_item", "union_item"):
        return Found(_text(_field(node, "name")) or "<anonymous>", CLASS, None, node, node)
    if t == "trait_item":
        return Found(
            _text(_field(node, "name")) or "<anonymous>", CLASS, _field(node, "body"), node, node
        )
    if t == "impl_item":
        return Found(
            _rust_type_name(_field(node, "type")),
            CLASS,
            _field(node, "body"),
            node,
            node,
            unit=False,
        )
    if t == "mod_item" and _field(node, "body") is not None:
        return Found(
            _text(_field(node, "name")) or "<anonymous>",
            None,
            None if _rust_test_module(node) else _field(node, "body"),
            node,
            node,
            unit=False,
        )
    return None


_RULES: dict[str, Callable[[Node, str | None], Found | None]] = {
    JAVASCRIPT: _js,
    TYPESCRIPT: _js,
    TSX: _js,
    GO: _go,
    JAVA: _java,
    RUST: _rust,
}


def _walk(
    node: Node,
    rule,
    path: str,
    scope: tuple[str, ...],
    parent_kind: str | None,
    in_func: bool,
    out: list[Symbol],
) -> None:
    stack = [(iter(node.named_children), scope, parent_kind, in_func)]
    while stack:
        children, scope, parent_kind, in_func = stack[-1]
        child = next(children, None)
        if child is None:
            stack.pop()
            continue
        found = rule(child, parent_kind)
        if found is None:
            stack.append((iter(child.named_children), scope, parent_kind, in_func))
            continue
        qual = (*scope, found.name)
        if not found.unit:
            if found.body is not None:
                stack.append((iter(found.body.named_children), qual, found.kind, in_func))
            continue
        kind = found.kind
        if kind == FUNCTION and parent_kind == CLASS:
            kind = METHOD
        out.append(
            Symbol(
                path=path,
                qualname=".".join(qual),
                kind=kind,
                start_line=found.start.start_point[0] + 1,
                end_line=found.end.end_point[0] + 1,
                col=found.start.start_point[1],
                nested=in_func,
            )
        )
        if found.body is not None:
            stack.append((iter(found.body.named_children), qual, kind, in_func or kind != CLASS))


def extract_symbols(source: bytes, path: str, tree: Tree | None = None) -> list[Symbol]:
    lang = language_of(path)
    if lang is None:
        return []
    if lang == PYTHON:
        return python_symbols.extract_symbols(source, path, tree)
    tree = tree or parse(source, lang)
    out: list[Symbol] = []
    _walk(tree.root_node, _RULES[lang], path, (), None, False, out)
    out.sort(key=lambda s: (s.start_line, -s.end_line))
    return out


_CALL_QUERY_SRC: dict[str, str] = {
    JAVASCRIPT: """
        (call_expression function: [
            (identifier) @callee
            (member_expression property: (property_identifier) @callee)
        ])
        (new_expression constructor: [
            (identifier) @callee
            (member_expression property: (property_identifier) @callee)
        ])
    """,
    TYPESCRIPT: """
        (call_expression function: [
            (identifier) @callee
            (member_expression property: (property_identifier) @callee)
        ])
        (new_expression constructor: [
            (identifier) @callee
            (member_expression property: (property_identifier) @callee)
        ])
    """,
    TSX: """
        (call_expression function: [
            (identifier) @callee
            (member_expression property: (property_identifier) @callee)
        ])
        (new_expression constructor: [
            (identifier) @callee
            (member_expression property: (property_identifier) @callee)
        ])
    """,
    GO: """
        (call_expression function: [
            (identifier) @callee
            (selector_expression field: (field_identifier) @callee)
        ])
    """,
    JAVA: """
        (method_invocation name: (identifier) @callee)
        (object_creation_expression type: [
            (type_identifier) @callee
            (generic_type (type_identifier) @callee)
        ])
    """,
    RUST: """
        (call_expression function: [
            (identifier) @callee
            (field_expression field: (field_identifier) @callee)
            (scoped_identifier name: (identifier) @callee)
        ])
    """,
}

_IDENT_NODE_TYPES: dict[str, frozenset[str]] = {
    PYTHON: frozenset({"identifier"}),
    JAVASCRIPT: frozenset({"identifier", "property_identifier", "shorthand_property_identifier"}),
    TYPESCRIPT: frozenset(
        {"identifier", "property_identifier", "type_identifier", "shorthand_property_identifier"}
    ),
    TSX: frozenset(
        {"identifier", "property_identifier", "type_identifier", "shorthand_property_identifier"}
    ),
    GO: frozenset({"identifier", "field_identifier", "type_identifier"}),
    JAVA: frozenset({"identifier", "type_identifier"}),
    RUST: frozenset({"identifier", "field_identifier", "type_identifier"}),
}


@cache
def _call_query(lang: str) -> Query | None:
    src = _CALL_QUERY_SRC.get(lang)
    if src is None:
        return None
    return Query(_grammar(lang), src)


def call_sites(tree: Tree, lang: str) -> list[tuple[str, int]]:
    """Every call site in `tree` as (callee name, 1-based line) across all 6 languages."""
    if lang == PYTHON:
        return python_symbols.call_sites(tree)
    query = _call_query(lang)
    if query is None:
        return []
    nodes = QueryCursor(query).captures(tree.root_node).get("callee", [])
    return [(n.text.decode("utf-8", "replace"), n.start_point[0] + 1) for n in nodes if n.text]


def _unquote(text: str) -> str:
    s = text.strip()
    if len(s) >= 2 and s[0] == s[-1] and s[0] in ("'", '"', "`"):
        return s[1:-1]
    return s


def extract_imports(tree: Tree, lang: str) -> list[str]:
    """Extract raw imported module/file specifiers from `tree` across all 6 languages."""
    out: list[str] = []
    seen: set[str] = set()

    def add(raw: str | None) -> None:
        if not raw:
            return
        cleaned = _unquote(raw).strip()
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            out.append(cleaned)

    stack = [tree.root_node]
    while stack:
        node = stack.pop()
        t = node.type
        if lang == PYTHON:
            if t == "import_statement":
                for child in node.named_children:
                    if child.type == "dotted_name":
                        add(_text(child))
                    elif child.type == "aliased_import":
                        add(_text(_field(child, "name")))
                continue
            if t == "import_from_statement":
                mod = _field(node, "module_name")
                add(_text(mod))
                continue
        elif lang in (JAVASCRIPT, TYPESCRIPT, TSX):
            if t in ("import_statement", "export_statement"):
                src = _field(node, "source")
                if src is not None:
                    add(_text(src))
                continue
            if t == "call_expression":
                fn = _field(node, "function")
                if fn is not None and _text(fn) in ("require", "import"):
                    args = _field(node, "arguments")
                    if args is not None and args.named_child_count > 0:
                        first = args.named_children[0]
                        if first.type in ("string", "template_string"):
                            add(_text(first))
        elif lang == GO:
            if t == "import_spec":
                add(_text(_field(node, "path")))
                continue
        elif lang == JAVA:
            if t == "import_declaration":
                for child in node.named_children:
                    if child.type in ("scoped_identifier", "identifier"):
                        add(_text(child))
                continue
        elif lang == RUST:
            if t == "use_declaration":
                arg = _field(node, "argument")
                if arg is not None:
                    raw = (_text(arg) or "").split("{", 1)[0].rstrip(":")
                    add(raw)
                continue
            if t == "mod_item" and _field(node, "body") is None:
                add(_text(_field(node, "name")))
                continue
        stack.extend(reversed(node.named_children))
    return out


def symbol_references(tree: Tree, lang: str) -> list[tuple[str, int, str]]:
    """AST-accurate identifier & call references (excluding comments/strings) as (name, line, kind)."""
    ident_types = _IDENT_NODE_TYPES.get(lang)
    if ident_types is None:
        return []
    call_positions: set[tuple[str, int]] = set(call_sites(tree, lang))
    out: list[tuple[str, int, str]] = []
    stack = [tree.root_node]
    while stack:
        node = stack.pop()
        if node.type in ident_types and node.text:
            name = node.text.decode("utf-8", "replace")
            line = node.start_point[0] + 1
            kind = "call" if (name, line) in call_positions else "reference"
            out.append((name, line, kind))
            continue
        if node.named_child_count:
            stack.extend(reversed(node.named_children))
    return out
