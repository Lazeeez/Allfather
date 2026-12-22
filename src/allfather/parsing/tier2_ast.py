"""Optional true Tree-sitter AST symbol extractor for Tier-2 languages (C/C++, C#, Ruby, PHP).

When the optional `allfather[languages]` grammars (`tree-sitter-cpp`, `tree-sitter-c-sharp`,
`tree-sitter-ruby`, `tree-sitter-php`) are installed, this module automatically upgrades
those languages from structural regex parsing to full C-side AST accuracy (handling
complex C++ templates, out-of-line qualified definitions, operators, C# attributes/records/
generics, Ruby metaprogramming blocks, and PHP namespaces/traits).

When a grammar is not installed, `extract_tier2_ast_symbols()` returns `None` and
`allfather.parsing.universal` falls back seamlessly to its zero-dependency structural parser.
"""

from __future__ import annotations

import importlib
import threading
from functools import cache

from tree_sitter import Language, Node, Parser

from allfather.parsing.python_symbols import CLASS, FUNCTION, METHOD, Symbol

_LANG_MODULES: dict[str, tuple[str, str]] = {
    "c": ("tree_sitter_cpp", "language"),
    "cpp": ("tree_sitter_cpp", "language"),
    "csharp": ("tree_sitter_c_sharp", "language"),
    "ruby": ("tree_sitter_ruby", "language"),
    "php": ("tree_sitter_php", "language_php"),
}

_THREAD_LOCAL = threading.local()


@cache
def _grammar(lang: str) -> Language | None:
    spec = _LANG_MODULES.get(lang)
    if spec is None:
        return None
    mod_name, fn_name = spec
    try:
        mod = importlib.import_module(mod_name)
        fn = getattr(mod, fn_name, None) or getattr(mod, "language", None)
        if fn is None:
            return None
        return Language(fn())
    except Exception:
        return None


def installed_tier2_grammars() -> list[str]:
    """Return canonical Tier-2 languages whose optional Tree-sitter grammar is importable."""
    out: list[str] = []
    for lang in ("cpp", "csharp", "ruby", "php"):
        if _grammar(lang) is not None:
            out.append(lang)
    return out


def _parser(lang: str) -> Parser | None:
    gram = _grammar(lang)
    if gram is None:
        return None
    parsers: dict[str, Parser] | None = getattr(_THREAD_LOCAL, "parsers", None)
    if parsers is None:
        parsers = {}
        _THREAD_LOCAL.parsers = parsers
    p = parsers.get(lang)
    if p is None:
        p = Parser(gram)
        parsers[lang] = p
    return p


def _node_text(node: Node | None) -> str:
    if node is None or node.text is None:
        return ""
    return node.text.decode("utf-8", "replace").strip()


def _cpp_declarator_name(node: Node | None) -> str:
    """Recursively unwrap C/C++ declarators (pointer, reference, template, qualified, operator)."""
    if node is None:
        return ""
    t = node.type
    if t in (
        "identifier",
        "field_identifier",
        "type_identifier",
        "destructor_name",
        "operator_name",
    ):
        return _node_text(node).replace(" ", "")
    if t == "qualified_identifier":
        scope = _cpp_declarator_name(node.child_by_field_name("scope"))
        name = _cpp_declarator_name(node.child_by_field_name("name"))
        if scope and name:
            return f"{scope}.{name}"
        return name or _node_text(node).replace("::", ".")
    if t == "template_type":
        return _cpp_declarator_name(node.child_by_field_name("name"))
    if t == "template_function":
        return _cpp_declarator_name(node.child_by_field_name("name"))
    inner = node.child_by_field_name("declarator")
    if inner is not None:
        return _cpp_declarator_name(inner)
    for child in node.named_children:
        if child.type in (
            "function_declarator",
            "pointer_declarator",
            "reference_declarator",
            "qualified_identifier",
            "field_identifier",
            "identifier",
            "destructor_name",
            "operator_name",
            "template_function",
        ):
            res = _cpp_declarator_name(child)
            if res:
                return res
    return ""


def _walk_cpp(node: Node, path: str, scopes: list[str], out: list[Symbol]) -> None:
    t = node.type
    if t in ("class_specifier", "struct_specifier", "union_specifier"):
        body = node.child_by_field_name("body")
        name = _node_text(node.child_by_field_name("name"))
        if body is not None and name:
            qual = ".".join((*scopes, name))
            out.append(
                Symbol(
                    path=path,
                    qualname=qual,
                    kind=CLASS,
                    start_line=node.start_point[0] + 1,
                    end_line=node.end_point[0] + 1,
                    col=node.start_point[1],
                )
            )
            scopes.append(name)
            for ch in body.named_children:
                _walk_cpp(ch, path, scopes, out)
            scopes.pop()
            return
    if t == "namespace_definition":
        body = node.child_by_field_name("body")
        name = _node_text(node.child_by_field_name("name")).replace("::", ".")
        if body is not None:
            pushed = False
            if name:
                scopes.append(name)
                pushed = True
            for ch in body.named_children:
                _walk_cpp(ch, path, scopes, out)
            if pushed:
                scopes.pop()
            return
    if t == "function_definition":
        decl = node.child_by_field_name("declarator")
        raw = _cpp_declarator_name(decl)
        if raw:
            qual = raw if "." in raw else ".".join((*scopes, raw))
            kind = METHOD if scopes or "." in raw else FUNCTION
            out.append(
                Symbol(
                    path=path,
                    qualname=qual,
                    kind=kind,
                    start_line=node.start_point[0] + 1,
                    end_line=node.end_point[0] + 1,
                    col=node.start_point[1],
                )
            )
        return
    for ch in node.named_children:
        _walk_cpp(ch, path, scopes, out)


def _walk_csharp(node: Node, path: str, scopes: list[str], out: list[Symbol]) -> None:
    t = node.type
    if t in (
        "class_declaration",
        "struct_declaration",
        "record_declaration",
        "interface_declaration",
        "enum_declaration",
    ):
        name = _node_text(node.child_by_field_name("name"))
        if name:
            qual = ".".join((*scopes, name))
            out.append(
                Symbol(
                    path=path,
                    qualname=qual,
                    kind=CLASS,
                    start_line=node.start_point[0] + 1,
                    end_line=node.end_point[0] + 1,
                    col=node.start_point[1],
                )
            )
            scopes.append(name)
            for ch in node.named_children:
                _walk_csharp(ch, path, scopes, out)
            scopes.pop()
            return
    if t in (
        "method_declaration",
        "constructor_declaration",
        "destructor_declaration",
        "operator_declaration",
        "property_declaration",
    ):
        name = _node_text(node.child_by_field_name("name"))
        if not name and t == "operator_declaration":
            op = _node_text(node.child_by_field_name("operator"))
            name = f"operator{op}" if op else "operator"
        if name:
            qual = ".".join((*scopes, name))
            out.append(
                Symbol(
                    path=path,
                    qualname=qual,
                    kind=METHOD if scopes else FUNCTION,
                    start_line=node.start_point[0] + 1,
                    end_line=node.end_point[0] + 1,
                    col=node.start_point[1],
                )
            )
        return
    for ch in node.named_children:
        _walk_csharp(ch, path, scopes, out)


def _walk_ruby(node: Node, path: str, scopes: list[str], out: list[Symbol]) -> None:
    t = node.type
    if t in ("class", "module"):
        name = _node_text(node.child_by_field_name("name")).replace("::", ".")
        if name:
            qual = ".".join((*scopes, name))
            out.append(
                Symbol(
                    path=path,
                    qualname=qual,
                    kind=CLASS,
                    start_line=node.start_point[0] + 1,
                    end_line=node.end_point[0] + 1,
                    col=node.start_point[1],
                )
            )
            scopes.append(name)
            for ch in node.named_children:
                _walk_ruby(ch, path, scopes, out)
            scopes.pop()
            return
    if t in ("method", "singleton_method"):
        name = _node_text(node.child_by_field_name("name"))
        if name:
            qual = ".".join((*scopes, name))
            out.append(
                Symbol(
                    path=path,
                    qualname=qual,
                    kind=METHOD if scopes else FUNCTION,
                    start_line=node.start_point[0] + 1,
                    end_line=node.end_point[0] + 1,
                    col=node.start_point[1],
                )
            )
        return
    for ch in node.named_children:
        _walk_ruby(ch, path, scopes, out)


def _walk_php(node: Node, path: str, scopes: list[str], out: list[Symbol]) -> None:
    t = node.type
    if t in ("class_declaration", "interface_declaration", "trait_declaration", "enum_declaration"):
        name = _node_text(node.child_by_field_name("name"))
        if name:
            qual = ".".join((*scopes, name))
            out.append(
                Symbol(
                    path=path,
                    qualname=qual,
                    kind=CLASS,
                    start_line=node.start_point[0] + 1,
                    end_line=node.end_point[0] + 1,
                    col=node.start_point[1],
                )
            )
            scopes.append(name)
            for ch in node.named_children:
                _walk_php(ch, path, scopes, out)
            scopes.pop()
            return
    if t in ("function_definition", "method_declaration"):
        name = _node_text(node.child_by_field_name("name"))
        if name:
            qual = ".".join((*scopes, name))
            out.append(
                Symbol(
                    path=path,
                    qualname=qual,
                    kind=METHOD if scopes else FUNCTION,
                    start_line=node.start_point[0] + 1,
                    end_line=node.end_point[0] + 1,
                    col=node.start_point[1],
                )
            )
        return
    for ch in node.named_children:
        _walk_php(ch, path, scopes, out)


def extract_tier2_ast_symbols(source: bytes, path: str, lang: str) -> list[Symbol] | None:
    """Parse `source` with the optional Tree-sitter grammar for `lang` if installed.

    Returns `None` if no optional Tree-sitter grammar is available for `lang` (signaling
    the caller to use the built-in zero-dependency universal parser).
    """
    p = _parser(lang)
    if p is None:
        return None
    tree = p.parse(source)
    out: list[Symbol] = []
    if lang in ("c", "cpp"):
        _walk_cpp(tree.root_node, path, [], out)
    elif lang == "csharp":
        _walk_csharp(tree.root_node, path, [], out)
    elif lang == "ruby":
        _walk_ruby(tree.root_node, path, [], out)
    elif lang == "php":
        _walk_php(tree.root_node, path, [], out)
    else:
        return None
    out.sort(key=lambda s: (s.start_line, -s.end_line))
    return out
