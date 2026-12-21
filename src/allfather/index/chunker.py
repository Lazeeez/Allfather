from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from allfather.parsing import symbols as multi
from allfather.parsing import universal
from allfather.parsing.python_symbols import Symbol, call_sites, extract_symbols, parse

MODULE = "module"


@dataclass(frozen=True, slots=True)
class Chunk:
    """One retrieval unit. `qualname` is empty for the module-level remainder."""

    qualname: str
    kind: str
    start_line: int
    end_line: int
    text: str
    calls: tuple[str, ...] = ()

    def id(self, path: str) -> str:
        return f"{path}::{self.qualname}" if self.qualname else path


def chunk_file(
    source: bytes,
    path: str,
    *,
    tree: Any = None,
    precomputed: tuple[list[Symbol], list[tuple[str, int]]] | None = None,
) -> list[Chunk]:
    """Split a file into retrieval units across all programming languages.

    Tier 1 (Python, JS, TS, TSX, Go, Java, Rust): Tree-sitter AST units + C-side call sites.
    Tier 2 (40+ languages) & Tier 3 (universal structural blocks): zero-dep universal parser.
    Each non-nested unit owns only the lines no inner unit claims; unclaimed non-blank lines
    form a module chunk used for file-level and module-level search.
    """
    if precomputed is not None:
        found, sites = precomputed
    else:
        t1 = multi.language_of(path)
        if t1 == multi.PYTHON or (t1 is None and not path):
            parsed = tree if tree is not None else parse(source)
            found = extract_symbols(source, path, parsed)
            sites = call_sites(parsed)
        elif t1 is not None:
            parsed = tree if tree is not None else multi.parse(source, t1)
            found = multi.extract_symbols(source, path, parsed)
            sites = multi.call_sites(parsed, t1)
        else:
            u_lang = universal.detect_language(path, allow_tier3=True)
            if u_lang is not None:
                found, sites, _, _ = universal.analyze_universal(source, path, u_lang)
            else:
                parsed = tree if tree is not None else parse(source)
                found = extract_symbols(source, path, parsed)
                sites = call_sites(parsed)
    lines = source.decode("utf-8", "replace").splitlines()
    units = [s for s in found if not s.nested]
    owner = [-1] * (len(lines) + 2)
    # Symbols are sorted outer-first by start line, so inner units overwrite their parents.
    for i, s in enumerate(units):
        for ln in range(s.start_line, min(s.end_line, len(lines)) + 1):
            owner[ln] = i
    owned: list[list[str]] = [[] for _ in units]
    module: list[str] = []
    for ln, text in enumerate(lines, start=1):
        (module if owner[ln] < 0 else owned[owner[ln]]).append(text)
    calls: list[dict[str, None]] = [{} for _ in units]
    for name, ln in sites:
        if 0 < ln < len(owner) and owner[ln] >= 0:
            calls[owner[ln]][name] = None
    chunks = [
        Chunk(s.qualname, s.kind, s.start_line, s.end_line, "\n".join(owned[i]), tuple(calls[i]))
        for i, s in enumerate(units)
    ]
    if any(t.strip() for t in module):
        chunks.append(Chunk("", MODULE, 1, len(lines), "\n".join(module)))
    return chunks
