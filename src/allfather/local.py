"""Incremental local working-tree search and localization engine.

Indexes any local directory (private repositories, uncommitted edits, multi-language projects)
using Allfather's shipped Tree-sitter parsers, code-aware BM25, int8 static embeddings,
LambdaMART function/file rankers, calibrated confidence model, and call graph—completely offline
with no PyTorch or Hugging Face downloads.
"""

from __future__ import annotations

import contextlib
import fnmatch
import hashlib
import heapq
import io
import json
import math
import os
import re
import shlex
import sqlite3
import subprocess
import threading
import time
import zipfile
import zlib
from collections import Counter, defaultdict
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path, PurePosixPath
from typing import Any

import numpy as np
import scipy.sparse as sp

from allfather.git_intel import LocalGitIntel
from allfather.index.chunker import MODULE, Chunk, chunk_file
from allfather.parsing import symbols as multi
from allfather.parsing import universal
from allfather.rank.browser import (
    FEATURES,
    extract,
    file_features,
    predict_many,
)
from allfather.rank.confidence import MIN_CHARS, confidence_features, predict_confidence
from allfather.rank.features import issue_fields
from allfather.rank.mentions import Mentions, module_name
from allfather.search.bm25 import BM25Index, BM25Params, TermVec, Vocab, tf_matrix, top_k
from allfather.search.epzero_index import (
    EpzeroMultiVectorIndex,
    EpzeroVectorIndex,
    default_ann_mode,
    default_ann_threshold,
    epzero_available,
)
from allfather.search.static import LocalStaticModel
from allfather.search.tokenize import code_counts
from allfather.search.trigram import TrigramIndex

_PATH_SPLIT = re.compile(r"[/._-]+")
_SKIP_DIRS = frozenset(
    {
        ".git",
        ".hg",
        ".svn",
        "node_modules",
        ".venv",
        "venv",
        "virtualenv",
        ".tox",
        ".nox",
        "__pycache__",
        "__pypackages__",
        ".eggs",
        ".cache",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
        "dist",
        "build",
        "out",
        "target",
        ".next",
        ".nuxt",
        ".svelte-kit",
        "coverage",
        "bower_components",
        "vendor",
        "site-packages",
    }
)
_MAX_FILE_BYTES = 1_000_000
_MAX_CALL_CANDIDATES = 64

EVIDENCE_GROUPS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("Words shared with the issue", ("bm25_rel", "bm25_logrank")),
    ("Words shared with the title", ("title_bm25_rel", "title_bm25_logrank")),
    ("Matches the issue's quoted code", ("code_bm25_rel", "code_bm25_logrank")),
    (
        "Its file matches the issue",
        (
            "file_max_rel",
            "file_max_logrank",
            "file_sum_rel",
            "file_sum_logrank",
            "rank_in_file",
            "units_in_file",
        ),
    ),
    (
        "Named in the issue",
        (
            "name_count",
            "name_in_code",
            "qual_mentioned",
            "class_count",
            "class_in_code",
            "name_ambiguity",
        ),
    ),
    (
        "In the traceback",
        ("frame_name", "frame_file", "frame_both", "last_frame_file", "last_frame_both"),
    ),
    ("Module or path mentioned", ("path_mentioned", "module_mentioned", "stem_count")),
    (
        "Close in meaning",
        (
            "sem",
            "sem_gap",
            "sem_logrank",
            "title_sem_gap",
            "title_sem_logrank",
            "file_sem_gap",
            "file_sem_logrank",
        ),
    ),
    (
        "Shape of the code",
        ("is_method", "is_class", "log_len", "is_private", "is_dunder", "is_init", "path_depth"),
    ),
)


def default_assets_dir() -> Path:
    env = os.environ.get("ALLFATHER_ASSETS_DIR")
    if env:
        return Path(env)
    pkg_assets = Path(__file__).resolve().parent / "_assets"
    if (pkg_assets / "ranker.json").is_file():
        return pkg_assets
    repo_assets = Path(__file__).resolve().parents[2] / "web" / "src" / "assets"
    if repo_assets.is_dir():
        return repo_assets
    user_cache = (
        Path(os.environ.get("LOCALAPPDATA") or (Path.home() / ".cache")) / "allfather" / "assets"
    )
    if (user_cache / "ranker.json").is_file():
        return user_cache
    cwd_assets = Path.cwd() / "web" / "src" / "assets"
    if cwd_assets.is_dir():
        return cwd_assets
    return repo_assets


_STRING_LITERAL_RE = re.compile(r'["\']([^"\'\\\n]{6,80})["\']')


def _unit_text(qualname: str, text: str) -> str:
    return f"{qualname}\n{text}"


def _signature_view_text(u: LocalUnit) -> str:
    """Focused semantic view (path, qualname, signature/header, error strings, callees)
    so long functions do not dilute their signature or error-message signal."""
    lines = [ln.strip() for ln in u.text.splitlines() if ln.strip()][:5]
    lits = list(dict.fromkeys(_STRING_LITERAL_RE.findall(u.text)))[:6]
    parts = [u.path, u.qualname, "\n".join(lines)]
    if lits:
        parts.append(" ".join(lits))
    if u.calls:
        parts.append("calls: " + " ".join(u.calls[:12]))
    return "\n".join(parts)


def _content_hash(text: str) -> bytes:
    return hashlib.blake2b(text.encode("utf-8", "replace"), digest_size=16).digest()


@dataclass(frozen=True, slots=True)
class LocalUnit:
    id: str
    path: str
    qualname: str
    kind: str
    start_line: int
    end_line: int
    text: str
    calls: tuple[str, ...]
    key: bytes


@dataclass(slots=True)
class _ParsedFile:
    mtime_ns: int
    size: int
    content_sha: bytes
    units: list[LocalUnit]
    term_counts: list[Counter[str]]
    path_terms: Counter[str]
    module_unit: LocalUnit | None = None
    imports: tuple[str, ...] = ()
    refs: tuple[tuple[str, int, str], ...] = ()


@dataclass(slots=True)
class _SnapshotView:
    ids: list[str]
    index: BM25Index
    file_of_doc: np.ndarray
    files: list[str]
    units: list[LocalUnit]
    names: Counter[str]
    graph: sp.csr_matrix
    graph_csc: sp.csc_matrix
    embeddings: np.ndarray | None
    id_to_row: dict[str, int]
    module_units: list[LocalUnit] = field(default_factory=list)
    imports_by_file: dict[str, tuple[str, ...]] = field(default_factory=dict)
    imported_by_file: dict[str, tuple[str, ...]] = field(default_factory=dict)
    raw_imports_by_file: dict[str, tuple[str, ...]] = field(default_factory=dict)
    refs_by_file: dict[str, tuple[tuple[str, int, str], ...]] = field(default_factory=dict)
    ann_index: EpzeroVectorIndex | None = None
    multi_vector_index: EpzeroMultiVectorIndex | None = None
    trigram_units: TrigramIndex | None = None
    trigram_all: TrigramIndex | None = None


@dataclass(frozen=True, slots=True)
class HitExplanation:
    id: str
    path: str
    qualname: str
    kind: str
    start_line: int
    end_line: int
    score: float
    bm25: float
    semantic: float | None
    reasons: tuple[str, ...]
    why: tuple[tuple[str, float], ...]
    callers: tuple[str, ...]
    callees: tuple[str, ...]
    text: str | None = None

    def to_dict(self, include_text: bool = False) -> dict[str, Any]:
        out: dict[str, Any] = {
            "id": self.id,
            "path": self.path,
            "qualname": self.qualname,
            "kind": self.kind,
            "start_line": self.start_line,
            "end_line": self.end_line,
            "score": round(self.score, 4),
            "bm25": round(self.bm25, 4),
            "semantic": round(self.semantic, 4) if self.semantic is not None else None,
            "reasons": list(self.reasons),
            "why": [[label, round(val, 4)] for label, val in self.why],
            "callers": list(self.callers),
            "callees": list(self.callees),
        }
        if include_text and self.text is not None:
            out["text"] = self.text
        return out


@dataclass(frozen=True, slots=True)
class FileHit:
    path: str
    score: float
    functions: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "score": round(self.score, 4),
            "functions": list(self.functions),
        }


@dataclass(frozen=True, slots=True)
class Diagnostics:
    confidence: float | None
    confidence_band: str
    top1_top2_margin: float
    lexical_semantic_agreement: float | None
    mention_coverage: float | None
    mentioned_symbols: int
    resolved_mentions: int
    file_dispersion: int
    pool_size: int
    guidance: str
    confidence_calibrated: bool = True
    raw_confidence: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "confidence": round(self.confidence, 4) if self.confidence is not None else None,
            "raw_confidence": (
                round(self.raw_confidence, 4) if self.raw_confidence is not None else None
            ),
            "confidence_band": self.confidence_band,
            "confidence_calibrated": self.confidence_calibrated,
            "top1_top2_margin": round(self.top1_top2_margin, 4),
            "lexical_semantic_agreement": (
                round(self.lexical_semantic_agreement, 4)
                if self.lexical_semantic_agreement is not None
                else None
            ),
            "mention_coverage": (
                round(self.mention_coverage, 4) if self.mention_coverage is not None else None
            ),
            "mentioned_symbols": self.mentioned_symbols,
            "resolved_mentions": self.resolved_mentions,
            "file_dispersion": self.file_dispersion,
            "pool_size": self.pool_size,
            "guidance": self.guidance,
        }


@dataclass(frozen=True, slots=True)
class LocateResult:
    root: str
    stage: str
    query_chars: int
    files_indexed: int
    units_indexed: int
    index_ms: float
    query_ms: float
    hits: tuple[HitExplanation, ...]
    files: tuple[FileHit, ...]
    diagnostics: Diagnostics
    co_changes: tuple[dict[str, Any], ...] = ()
    related_tests: tuple[dict[str, Any], ...] = ()
    similar_commits: tuple[dict[str, Any], ...] = ()
    hypotheses: tuple[dict[str, str], ...] = ()
    recommended_count: int | None = None

    def to_dict(self, include_text: bool = False) -> dict[str, Any]:
        out: dict[str, Any] = {
            "root": self.root,
            "stage": self.stage,
            "query_chars": self.query_chars,
            "files_indexed": self.files_indexed,
            "units_indexed": self.units_indexed,
            "index_ms": round(self.index_ms, 1),
            "query_ms": round(self.query_ms, 1),
            "diagnostics": self.diagnostics.to_dict(),
            "hits": [h.to_dict(include_text=include_text) for h in self.hits],
            "files": [f.to_dict() for f in self.files],
        }
        if self.co_changes:
            out["co_changes"] = list(self.co_changes)
        if self.related_tests:
            out["related_tests"] = list(self.related_tests)
        if self.similar_commits:
            out["similar_commits"] = list(self.similar_commits)
        if self.hypotheses:
            out["hypotheses"] = list(self.hypotheses)
        if self.recommended_count is not None:
            out["recommended_count"] = self.recommended_count
        return out


def _list_repo_files(
    root: Path,
    languages: frozenset[str],
    scope: str | None,
    *,
    allow_universal: bool = True,
) -> list[str]:
    norm_scope = scope.strip("/").replace("\\", "/") if scope else None
    prefix = f"{norm_scope}/" if norm_scope else ""

    def _keep(rel: str) -> bool:
        t1 = multi.language_of(rel)
        if t1 is not None and t1 in languages:
            return True
        return allow_universal and universal.detect_language(rel, allow_tier3=True) is not None

    git_dir = root / ".git"
    if git_dir.exists():
        try:
            proc = subprocess.run(
                ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
                cwd=root,
                capture_output=True,
                check=False,
                timeout=15,
            )
            if proc.returncode == 0:
                paths: list[str] = []
                for raw in proc.stdout.decode("utf-8", "replace").split("\0"):
                    if not raw:
                        continue
                    rel = raw.replace("\\", "/")
                    if prefix and not (rel.startswith(prefix) or rel == norm_scope):
                        continue
                    if any(part in _SKIP_DIRS for part in rel.split("/")[:-1]):
                        continue
                    if _keep(rel):
                        paths.append(rel)
                return sorted(dict.fromkeys(paths))
        except (OSError, subprocess.SubprocessError):
            pass

    found: list[str] = []
    start = root / norm_scope if norm_scope else root
    if not start.exists():
        return []
    if start.is_file():
        rel = start.relative_to(root).as_posix()
        return [rel] if _keep(rel) else []
    for dirpath, dirnames, filenames in os.walk(start):
        dirnames[:] = sorted(d for d in dirnames if d not in _SKIP_DIRS and not d.startswith("."))
        base = Path(dirpath)
        for name in sorted(filenames):
            full = base / name
            rel = full.relative_to(root).as_posix()
            if _keep(rel):
                found.append(rel)
    return sorted(found)


def _path_tokens(path: str) -> Counter[str]:
    stem = (
        path.removesuffix(".py")
        if path.endswith(".py") or "." not in path
        else path.rsplit(".", 1)[0]
    )
    return code_counts(" ".join(_PATH_SPLIT.split(stem)))


def _parse_local_file(root: Path, rel: str, st: os.stat_result) -> _ParsedFile | None:
    if st.st_size > _MAX_FILE_BYTES:
        return None
    try:
        raw = (root / rel).read_bytes()
    except OSError:
        return None
    if b"\0" in raw:
        return None
    sha = hashlib.blake2b(raw, digest_size=16).digest()
    t1 = multi.language_of(rel)
    try:
        if t1 is not None:
            tree = multi.parse(raw, t1)
            chunks: list[Chunk] = chunk_file(raw, rel, tree=tree)
            imports = tuple(multi.extract_imports(tree, t1))
            refs = tuple(multi.symbol_references(tree, t1))
        else:
            u_lang = universal.detect_language(rel, allow_tier3=True)
            if u_lang is not None:
                syms, sites, u_imports, u_refs = universal.analyze_universal(raw, rel, u_lang)
                chunks = chunk_file(raw, rel, precomputed=(syms, sites))
                imports = tuple(u_imports)
                refs = tuple(u_refs)
            else:
                chunks = chunk_file(raw, rel)
                imports = ()
                refs = ()
    except Exception:
        return None
    units: list[LocalUnit] = []
    term_counts: list[Counter[str]] = []
    module_unit: LocalUnit | None = None
    for c in chunks:
        if not c.text.strip():
            continue
        if c.kind == MODULE:
            ut = _unit_text("<module>", c.text)
            module_unit = LocalUnit(
                id=f"{rel}::<module>",
                path=rel,
                qualname="<module>",
                kind=MODULE,
                start_line=c.start_line,
                end_line=c.end_line,
                text=c.text,
                calls=c.calls,
                key=_content_hash(ut),
            )
            continue
        ut = _unit_text(c.qualname, c.text)
        units.append(
            LocalUnit(
                id=f"{rel}::{c.qualname}",
                path=rel,
                qualname=c.qualname,
                kind=c.kind,
                start_line=c.start_line,
                end_line=c.end_line,
                text=c.text,
                calls=c.calls,
                key=_content_hash(ut),
            )
        )
        term_counts.append(code_counts(ut))
    return _ParsedFile(
        mtime_ns=st.st_mtime_ns,
        size=st.st_size,
        content_sha=sha,
        units=units,
        term_counts=term_counts,
        path_terms=_path_tokens(rel),
        module_unit=module_unit,
        imports=imports,
        refs=refs,
    )


def _resolve_import(
    src_path: str, spec: str, all_files: set[str], by_module: dict[str, list[str]]
) -> list[str]:
    """Resolve a raw language import/include specifier to one or more repository file paths."""
    lang = universal.detect_language(src_path, allow_tier3=True) or multi.PYTHON
    src_dir = PurePosixPath(src_path).parent

    if spec in all_files:
        return [spec]
    if "/" in spec:
        suffix = "/" + spec.lstrip("./")
        exact_suffix = [f for f in all_files if f == spec.lstrip("./") or f.endswith(suffix)]
        if exact_suffix:
            return sorted(exact_suffix)[:4]

    if spec.startswith(".") and lang in (
        multi.JAVASCRIPT,
        multi.TYPESCRIPT,
        multi.TSX,
        "ruby",
        "php",
        "dart",
        "c",
        "cpp",
        "shell",
    ):
        base = os.path.normpath((src_dir / spec).as_posix()).replace("\\", "/")
        if base in all_files:
            return [base]
        for ext in (
            ".ts",
            ".tsx",
            ".js",
            ".jsx",
            ".mts",
            ".mjs",
            ".cjs",
            ".cts",
            ".rb",
            ".php",
            ".dart",
            ".h",
            ".hpp",
            ".hh",
            ".c",
            ".cpp",
            ".sh",
        ):
            if f"{base}{ext}" in all_files:
                return [f"{base}{ext}"]
        for idx in ("/index.ts", "/index.tsx", "/index.js", "/index.jsx"):
            if f"{base}{idx}" in all_files:
                return [f"{base}{idx}"]
        return []

    if lang in ("c", "cpp", "objc"):
        rel_h = os.path.normpath((src_dir / spec).as_posix()).replace("\\", "/")
        if rel_h in all_files:
            return [rel_h]
        matches = [f for f in all_files if f.endswith("/" + spec) or f == spec]
        if matches:
            return sorted(matches)[:4]

    if lang == multi.RUST:
        cleaned = spec.replace("crate::", "").replace("super::", "").replace("self::", "")
        parts = [p for p in cleaned.split("::") if p and p != "*"]
        if len(parts) == 1:
            sib = (src_dir / f"{parts[0]}.rs").as_posix().lstrip("./")
            if sib in all_files:
                return [sib]
            sib_mod = (src_dir / parts[0] / "mod.rs").as_posix().lstrip("./")
            if sib_mod in all_files:
                return [sib_mod]
        for cut in range(len(parts), 0, -1):
            key = ".".join(parts[:cut])
            if key in by_module:
                return by_module[key][:4]
        return []

    if lang == multi.GO:
        tail = spec.strip("/")
        hits = [
            f
            for f in all_files
            if f.endswith(".go") and (f"/{tail}/" in f"/{f}" or f.startswith(f"{tail}/"))
        ]
        return sorted(hits)[:6]

    norm_mod = spec.lstrip(".").replace("/", ".")
    if norm_mod in by_module:
        return by_module[norm_mod][:4]
    parts = norm_mod.split(".")
    for cut in range(len(parts) - 1, 0, -1):
        prefix = ".".join(parts[:cut])
        if prefix in by_module:
            return by_module[prefix][:4]
    return []


def _build_import_graph(
    files: list[str], raw_imports: dict[str, tuple[str, ...]]
) -> tuple[dict[str, tuple[str, ...]], dict[str, tuple[str, ...]]]:
    all_files = set(files)
    by_module: dict[str, list[str]] = defaultdict(list)
    for f in files:
        mod = module_name(f, multilang=True)
        raw_mod = (
            f.rsplit(".", 1)[0].removesuffix("/__init__").removesuffix("/index").replace("/", ".")
        )
        for key in dict.fromkeys((mod, raw_mod)):
            if not key:
                continue
            by_module[key].append(f)
            parts = key.split(".")
            if len(parts) >= 2:
                by_module[".".join(parts[-2:])].append(f)
    imports_by: dict[str, tuple[str, ...]] = {}
    imported_by_sets: dict[str, set[str]] = defaultdict(set)
    # Link C/C++ header <-> implementation siblings and C# namespace `using` statements.
    _c_hdr_exts = (".h", ".hpp", ".hh", ".hxx")
    _c_src_exts = (".c", ".cc", ".cpp", ".cxx", ".mm")
    c_headers_by_stem: dict[str, list[str]] = defaultdict(list)
    cs_files_by_ns: dict[str, list[str]] = defaultdict(list)
    for f in files:
        low = f.lower()
        for ext in _c_hdr_exts:
            if low.endswith(ext):
                stem = low.rsplit("/", 1)[-1][: -len(ext)].removesuffix("-inl")
                if stem:
                    c_headers_by_stem[stem].append(f)
                break
        if low.endswith(".cs"):
            dir_parts = (
                [p for p in f.rsplit("/", 1)[0].split("/") if p and p not in ("src", "lib")]
                if "/" in f
                else []
            )
            for k in range(len(dir_parts)):
                ns_key = ".".join(dir_parts[k:]).lower()
                if ns_key:
                    cs_files_by_ns[ns_key].append(f)
    for f in files:
        resolved: list[str] = []
        seen: set[str] = set()
        for spec in raw_imports.get(f, ()):
            for target in _resolve_import(f, spec, all_files, by_module):
                if target != f and target not in seen:
                    seen.add(target)
                    resolved.append(target)
                    imported_by_sets[target].add(f)
            if f.lower().endswith(".cs") and "." in spec:
                spec_low = spec.lower()
                for cand in (spec_low, spec_low.rsplit(".", 1)[-1]):
                    for target in cs_files_by_ns.get(cand, ())[:6]:
                        if target != f and target not in seen:
                            seen.add(target)
                            resolved.append(target)
                            imported_by_sets[target].add(f)
        low = f.lower()
        for ext in _c_src_exts:
            if low.endswith(ext):
                stem = low.rsplit("/", 1)[-1][: -len(ext)]
                for hdr in c_headers_by_stem.get(stem, ()):
                    if hdr != f and hdr not in seen:
                        seen.add(hdr)
                        resolved.append(hdr)
                        imported_by_sets[hdr].add(f)
                break
        imports_by[f] = tuple(resolved)
    imported_by = {f: tuple(sorted(imported_by_sets.get(f, ()))) for f in files}
    return imports_by, imported_by


def _lang_family(path: str) -> str:
    lang = universal.detect_language(path, allow_tier3=True) or multi.PYTHON
    if lang in (multi.JAVASCRIPT, multi.TYPESCRIPT, multi.TSX, "vue", "svelte", "astro"):
        return "jsts"
    if lang in ("c", "cpp", "objc"):
        return "cfamily"
    return lang


def _build_call_graph(
    units: list[LocalUnit], file_of_doc: np.ndarray, max_fanout: int = 5
) -> sp.csr_matrix:
    n_docs = len(units)
    if not n_docs:
        return sp.csr_matrix((0, 0), dtype=np.float32)
    lang_ids: dict[str, int] = {}
    doc_lang = np.array(
        [lang_ids.setdefault(_lang_family(u.path), len(lang_ids)) for u in units],
        dtype=np.int32,
    )
    name_ids: dict[str, int] = {}
    def_name = np.array(
        [name_ids.setdefault(u.qualname.rsplit(".", 1)[-1], len(name_ids)) for u in units],
        dtype=np.int32,
    )
    call_rows_list: list[int] = []
    call_names_list: list[int] = []
    for idx, u in enumerate(units):
        for callee in u.calls:
            call_rows_list.append(idx)
            call_names_list.append(name_ids.setdefault(callee, len(name_ids)))
    if not call_rows_list:
        return sp.csr_matrix((n_docs, n_docs), dtype=np.float32)
    caller_of_call = np.array(call_rows_list, dtype=np.int64)
    call_name = np.array(call_names_list, dtype=np.int32)

    order = np.argsort(def_name, kind="stable")
    by_name = def_name[order]
    lo = np.searchsorted(by_name, call_name, "left")
    n_cand = np.searchsorted(by_name, call_name, "right") - lo
    n_cand[n_cand > _MAX_CALL_CANDIDATES] = 0

    call_idx = np.repeat(np.arange(len(call_name)), n_cand)
    if not len(call_idx):
        return sp.csr_matrix((n_docs, n_docs), dtype=np.float32)
    first = np.repeat(np.cumsum(n_cand) - n_cand, n_cand)
    cand = order[lo[call_idx] + np.arange(len(call_idx)) - first]
    caller = caller_of_call[call_idx]

    same_lang = (cand != caller) & (doc_lang[cand] == doc_lang[caller])
    same_file = same_lang & (file_of_doc[cand] == file_of_doc[caller])
    has_local = np.bincount(call_idx, weights=same_file, minlength=len(call_name)) > 0
    keep = same_lang & (same_file | ~has_local[call_idx])
    kept = np.bincount(call_idx[keep], minlength=len(call_name))
    keep &= kept[call_idx] <= max_fanout
    if not keep.any():
        return sp.csr_matrix((n_docs, n_docs), dtype=np.float32)

    weight = 1.0 / kept[call_idx[keep]]
    g = sp.csr_matrix(
        (weight.astype(np.float32), (caller[keep], cand[keep])), shape=(n_docs, n_docs)
    )
    g.sum_duplicates()
    return g


def _explain_candidates(
    stage: dict[str, Any],
    X: np.ndarray,
    scores: np.ndarray,
    top_indices: list[int],
) -> list[tuple[tuple[str, float], ...]]:
    feats: list[str] = stage["features"]
    col = {name: i for i, name in enumerate(feats)}
    groups = [(label, [col[f] for f in names if f in col]) for label, names in EVIDENCE_GROUPS]
    groups = [(label, idxs) for label, idxs in groups if idxs]
    if not len(X) or not groups or not top_indices:
        return [() for _ in top_indices]
    medians = np.median(X, axis=0).astype(np.float32)
    n_groups = len(groups)
    batch = np.repeat(X[top_indices], n_groups, axis=0)
    for g_idx, (_, idxs) in enumerate(groups):
        batch[g_idx::n_groups, idxs] = medians[idxs]
    perturbed_scores = predict_many(stage, batch).reshape(len(top_indices), n_groups)
    out: list[tuple[tuple[str, float], ...]] = []
    for row_pos, idx in enumerate(top_indices):
        base = float(scores[idx])
        contribs: list[tuple[str, float]] = []
        for g_idx, (label, _) in enumerate(groups):
            delta = base - float(perturbed_scores[row_pos, g_idx])
            if abs(delta) > 1e-3:
                contribs.append((label, delta))
        contribs.sort(key=lambda item: -abs(item[1]))
        out.append(tuple(contribs[:5]))
    return out


def _reasons_for_row(x: np.ndarray, features: list[str]) -> tuple[str, ...]:
    col = {f: i for i, f in enumerate(features)}
    out: list[str] = []
    if x[col["last_frame_both"]] > 0 or x[col["frame_both"]] > 0:
        out.append("in the traceback")
    elif x[col["frame_file"]] > 0:
        out.append("file in traceback")
    if x[col["qual_mentioned"]] > 0:
        out.append("qualified name mentioned")
    elif x[col["name_in_code"]] > 0:
        out.append("named in code span")
    elif x[col["name_count"]] > 0:
        out.append("named in issue")
    if x[col["path_mentioned"]] > 0:
        out.append("path mentioned")
    elif x[col["module_mentioned"]] > 0:
        out.append("module mentioned")
    if x[col["class_in_code"]] > 0:
        out.append("class named")
    return tuple(out)


# Empirical Platt recalibration for Tier-2 universal languages (C++, C#, Ruby, PHP, Kotlin)
# fitted on 75 real mined bugs (PACE job 7867662; raw Brier 0.1856 -> calibrated Brier 0.1709).
_TIER2_PLATT_A = 1.1504
_TIER2_PLATT_B = -0.6134


def _apply_tier2_platt(prob: float) -> float:
    p = max(1e-4, min(1.0 - 1e-4, float(prob)))
    z = _TIER2_PLATT_A * math.log(p / (1.0 - p)) + _TIER2_PLATT_B
    return 1.0 / (1.0 + math.exp(-max(-20.0, min(20.0, z))))


def _confidence_band(prob: float | None, model: dict[str, Any] | None) -> str:
    if prob is None:
        return "too_short"
    bands = (model or {}).get("bands", {"high": 0.8, "medium": 0.5})
    if prob >= float(bands.get("high", 0.8)):
        return "high"
    if prob >= float(bands.get("medium", 0.5)):
        return "medium"
    return "low"


def _build_guidance(
    band: str,
    prob: float | None,
    agreement: float | None,
    mention_cov: float | None,
    dispersion: int,
) -> str:
    if band == "too_short":
        return (
            "Query is very short (<50 chars); confidence is uncalibrated. "
            "Treat top hits as leads and add error messages, symbols, or stack traces."
        )
    pct = round((prob or 0.0) * 100)
    notes: list[str] = []
    if agreement is not None and agreement < 0.2:
        notes.append("lexical and semantic retrievers disagree")
    if mention_cov is not None and mention_cov < 0.35:
        notes.append("most identifiers in the report did not match local symbols")
    if dispersion >= 7:
        notes.append(f"top-10 spans {dispersion} different files")
    suffix = f" ({'; '.join(notes)})" if notes else ""
    if band == "high":
        return (
            f"High confidence (~{pct}% hit@10){suffix}. "
            "Inspect the top 1-3 functions directly before doing broad repository search."
        )
    if band == "medium":
        return (
            f"Medium confidence (~{pct}% hit@10){suffix}. "
            "Verify the top 3-5 candidates and check callers/callees before committing to an edit."
        )
    return (
        f"Low confidence (~{pct}% hit@10){suffix}. "
        "Do NOT anchor on #1; widen search with grep/file exploration and verify assumptions."
    )


_CACHE_SCHEMA_VERSION = "v4"
_SNAPSHOT_SCHEMA_VERSION = "s2"


def _default_local_cache_path(root: Path) -> Path:
    base = Path(
        os.environ.get("ALLFATHER_LOCAL_CACHE_DIR")
        or (Path.home() / ".cache" / "allfather" / "local")
    )
    key = hashlib.blake2b(str(root).encode("utf-8", "replace"), digest_size=12).hexdigest()
    return base / f"{key}.sqlite"


def _snapshot_cache_path(
    root: Path, *, include_tests: bool = False, scope: str | None = None
) -> Path:
    base = _default_local_cache_path(root)
    tag = "t" if include_tests else "n"
    if scope:
        sh = hashlib.blake2b(scope.encode("utf-8", "replace"), digest_size=4).hexdigest()
        return base.with_name(f"{base.stem}.{tag}.{sh}.snap.npz")
    return base.with_name(f"{base.stem}.{tag}.snap.npz")


def _serialize_unit(u: LocalUnit) -> list[Any]:
    return [
        u.id,
        u.path,
        u.qualname,
        u.kind,
        u.start_line,
        u.end_line,
        u.text,
        list(u.calls),
        u.key.hex(),
    ]


def _deserialize_unit(raw: list[Any]) -> LocalUnit:
    return LocalUnit(
        id=str(raw[0]),
        path=str(raw[1]),
        qualname=str(raw[2]),
        kind=str(raw[3]),
        start_line=int(raw[4]),
        end_line=int(raw[5]),
        text=str(raw[6]),
        calls=tuple(str(c) for c in raw[7]),
        key=bytes.fromhex(str(raw[8])),
    )


def _serialize_parsed_file(pf: _ParsedFile) -> bytes:
    payload = {
        "m": pf.mtime_ns,
        "s": pf.size,
        "h": pf.content_sha.hex(),
        "u": [_serialize_unit(u) for u in pf.units],
        "tc": [dict(tc) for tc in pf.term_counts],
        "pt": dict(pf.path_terms),
        "mu": _serialize_unit(pf.module_unit) if pf.module_unit is not None else None,
        "imp": list(pf.imports),
        "ref": [[n, ln, k] for n, ln, k in pf.refs],
    }
    return zlib.compress(json.dumps(payload, separators=(",", ":")).encode("utf-8"), level=1)


def _deserialize_parsed_file(blob: bytes) -> _ParsedFile:
    data = json.loads(zlib.decompress(blob).decode("utf-8"))
    return _ParsedFile(
        mtime_ns=int(data["m"]),
        size=int(data["s"]),
        content_sha=bytes.fromhex(str(data["h"])),
        units=[_deserialize_unit(u) for u in data["u"]],
        term_counts=[Counter({str(k): int(v) for k, v in tc.items()}) for tc in data["tc"]],
        path_terms=Counter({str(k): int(v) for k, v in data["pt"].items()}),
        module_unit=_deserialize_unit(data["mu"]) if data.get("mu") is not None else None,
        imports=tuple(str(x) for x in data.get("imp", ())),
        refs=tuple((str(r[0]), int(r[1]), str(r[2])) for r in data.get("ref", ())),
    )


def _save_snapshot_cache(path: Path, sig_digest: str, vocab: Vocab, view: _SnapshotView) -> None:
    vocab_terms = [""] * len(vocab._ids)
    for term, idx in vocab._ids.items():
        vocab_terms[idx] = term
    meta = {
        "version": _SNAPSHOT_SCHEMA_VERSION,
        "sig_digest": sig_digest,
        "vocab": vocab_terms,
        "ids": view.ids,
        "files": view.files,
        "units": [_serialize_unit(u) for u in view.units],
        "module_units": [_serialize_unit(u) for u in view.module_units],
        "names": dict(view.names),
        "imports_by_file": {k: list(v) for k, v in view.imports_by_file.items()},
        "imported_by_file": {k: list(v) for k, v in view.imported_by_file.items()},
        "raw_imports_by_file": {k: list(v) for k, v in view.raw_imports_by_file.items()},
        "refs_by_file": {
            k: [[n, ln, kind] for n, ln, kind in v] for k, v in view.refs_by_file.items()
        },
    }
    arr_buf = io.BytesIO()
    arrays: dict[str, np.ndarray] = {
        "bm25_data": view.index.matrix.data,
        "bm25_indices": view.index.matrix.indices,
        "bm25_indptr": view.index.matrix.indptr,
        "bm25_shape": np.asarray(view.index.matrix.shape, dtype=np.int64),
        "bm25_idf": view.index.idf,
        "bm25_lengths": view.index.lengths,
        "file_of_doc": view.file_of_doc,
        "graph_data": view.graph.data,
        "graph_indices": view.graph.indices,
        "graph_indptr": view.graph.indptr,
        "graph_shape": np.asarray(view.graph.shape, dtype=np.int64),
    }
    if view.embeddings is not None:
        arrays["embeddings"] = view.embeddings
    np.savez(arr_buf, **arrays)

    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_snap = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        with zipfile.ZipFile(tmp_snap, "w", compression=zipfile.ZIP_STORED) as zf:
            zf.writestr(
                "meta.json",
                json.dumps(meta, separators=(",", ":")).encode("utf-8"),
                compress_type=zipfile.ZIP_DEFLATED,
            )
            zf.writestr("arrays.npz", arr_buf.getvalue())
        os.replace(tmp_snap, path)
    except Exception:
        with contextlib.suppress(OSError):
            tmp_snap.unlink()
        raise


def _load_snapshot_cache(path: Path, sig_digest: str) -> tuple[Vocab, _SnapshotView] | None:
    with zipfile.ZipFile(path, "r") as zf:
        meta = json.loads(zf.read("meta.json").decode("utf-8"))
        if (
            not isinstance(meta, dict)
            or meta.get("version") != _SNAPSHOT_SCHEMA_VERSION
            or meta.get("sig_digest") != sig_digest
        ):
            return None
        with np.load(io.BytesIO(zf.read("arrays.npz")), allow_pickle=False) as arrs:
            bm25_shape = tuple(int(x) for x in arrs["bm25_shape"].tolist())
            bm25 = BM25Index.__new__(BM25Index)
            bm25.matrix = sp.csc_matrix(
                (arrs["bm25_data"], arrs["bm25_indices"], arrs["bm25_indptr"]),
                shape=bm25_shape,
            )
            bm25.idf = arrs["bm25_idf"].astype(np.float32, copy=True)
            bm25.lengths = arrs["bm25_lengths"].astype(np.float32, copy=True)
            bm25.n_docs = bm25_shape[0]
            file_of_doc = arrs["file_of_doc"].astype(np.int64, copy=True)
            graph_shape = tuple(int(x) for x in arrs["graph_shape"].tolist())
            graph = sp.csr_matrix(
                (arrs["graph_data"], arrs["graph_indices"], arrs["graph_indptr"]),
                shape=graph_shape,
            )
            embeddings = (
                arrs["embeddings"].astype(np.float32, copy=True) if "embeddings" in arrs else None
            )

    vocab = Vocab()
    vocab._ids = {str(term): idx for idx, term in enumerate(meta["vocab"])}
    ids = [str(x) for x in meta["ids"]]
    units = [_deserialize_unit(u) for u in meta["units"]]
    module_units = [_deserialize_unit(u) for u in meta.get("module_units", ())]
    view = _SnapshotView(
        ids=ids,
        index=bm25,
        file_of_doc=file_of_doc,
        files=[str(f) for f in meta["files"]],
        units=units,
        names=Counter({str(k): int(v) for k, v in meta["names"].items()}),
        graph=graph,
        graph_csc=graph.tocsc(),
        embeddings=embeddings,
        id_to_row={uid: idx for idx, uid in enumerate(ids)},
        module_units=module_units,
        imports_by_file={
            str(k): tuple(str(x) for x in v) for k, v in meta.get("imports_by_file", {}).items()
        },
        imported_by_file={
            str(k): tuple(str(x) for x in v) for k, v in meta.get("imported_by_file", {}).items()
        },
        raw_imports_by_file={
            str(k): tuple(str(x) for x in v) for k, v in meta.get("raw_imports_by_file", {}).items()
        },
        refs_by_file={
            str(k): tuple((str(r[0]), int(r[1]), str(r[2])) for r in v)
            for k, v in meta.get("refs_by_file", {}).items()
        },
    )
    return vocab, view


class _LocalDiskCache:
    """Content-addressed SQLite cache for parsed local files and static unit vectors."""

    def __init__(self, path: Path) -> None:
        self._conn: sqlite3.Connection | None = None
        self._lock = threading.Lock()
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            conn = sqlite3.connect(str(path), timeout=5.0, check_same_thread=False)
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            conn.execute(
                "CREATE TABLE IF NOT EXISTS files ("
                "rel TEXT PRIMARY KEY, mtime_ns INTEGER, size INTEGER, payload BLOB)"
            )
            conn.execute("CREATE TABLE IF NOT EXISTS vectors (unit_key BLOB PRIMARY KEY, vec BLOB)")
            conn.execute("CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT)")
            row = conn.execute("SELECT v FROM meta WHERE k='version'").fetchone()
            if row is None or row[0] != _CACHE_SCHEMA_VERSION:
                conn.execute("DELETE FROM files")
                conn.execute("DELETE FROM vectors")
                conn.execute(
                    "INSERT OR REPLACE INTO meta(k, v) VALUES('version', ?)",
                    (_CACHE_SCHEMA_VERSION,),
                )
                conn.commit()
            self._conn = conn
        except (OSError, sqlite3.Error):
            self._conn = None

    def get_file(self, rel: str, mtime_ns: int, size: int) -> _ParsedFile | None:
        with self._lock:
            if self._conn is None:
                return None
            try:
                row = self._conn.execute(
                    "SELECT payload FROM files WHERE rel=? AND mtime_ns=? AND size=?",
                    (rel, mtime_ns, size),
                ).fetchone()
                if row is None:
                    return None
                return _deserialize_parsed_file(row[0])
            except (
                sqlite3.Error,
                zlib.error,
                json.JSONDecodeError,
                KeyError,
                ValueError,
                TypeError,
            ):
                return None

    def put_files(self, items: list[tuple[str, _ParsedFile]]) -> None:
        if not items:
            return
        with self._lock:
            if self._conn is None:
                return
            try:
                self._conn.executemany(
                    "INSERT OR REPLACE INTO files(rel, mtime_ns, size, payload) VALUES(?, ?, ?, ?)",
                    [(rel, pf.mtime_ns, pf.size, _serialize_parsed_file(pf)) for rel, pf in items],
                )
                self._conn.commit()
            except sqlite3.Error:
                pass

    def get_vectors(self, keys: list[bytes], dim: int) -> dict[bytes, np.ndarray]:
        if not keys:
            return {}
        out: dict[bytes, np.ndarray] = {}
        with self._lock:
            if self._conn is None:
                return {}
            try:
                for start in range(0, len(keys), 500):
                    chunk = keys[start : start + 500]
                    q = ",".join("?" for _ in chunk)
                    for k, blob in self._conn.execute(
                        f"SELECT unit_key, vec FROM vectors WHERE unit_key IN ({q})", chunk
                    ):
                        arr = np.frombuffer(blob, dtype=np.float32)
                        if arr.size == dim:
                            out[bytes(k)] = arr.copy()
            except sqlite3.Error:
                return {}
        return out

    def put_vectors(self, items: list[tuple[bytes, np.ndarray]]) -> None:
        if not items:
            return
        with self._lock:
            if self._conn is None:
                return
            try:
                self._conn.executemany(
                    "INSERT OR REPLACE INTO vectors(unit_key, vec) VALUES(?, ?)",
                    [(k, np.asarray(v, dtype=np.float32).tobytes()) for k, v in items],
                )
                self._conn.commit()
            except sqlite3.Error:
                pass

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                with contextlib.suppress(sqlite3.Error):
                    self._conn.close()
                self._conn = None


def default_reranker_adapter() -> Path | None:
    """Locate the shipped multilingual Qwen3 LoRA adapter when both config and weights exist."""
    env = os.environ.get("ALLFATHER_RERANK_ADAPTER")
    if env:
        p = Path(env)
        if (p / "adapter_config.json").is_file() and (
            (p / "adapter_model.safetensors").is_file() or (p / "adapter_model.bin").is_file()
        ):
            return p
        return None
    repo_root = Path(__file__).resolve().parents[2]
    for cand in (
        repo_root / "models" / "ce_universal",
        repo_root / "models" / "ce_multi" / "A" / "foldall",
        repo_root / "models" / "ce_adapter",
        Path.cwd() / "models" / "ce_universal",
        Path.cwd() / "models" / "ce_multi" / "A" / "foldall",
    ):
        if (cand / "adapter_config.json").is_file() and (
            (cand / "adapter_model.safetensors").is_file() or (cand / "adapter_model.bin").is_file()
        ):
            return cand
    return None


def _enrich_universal_mentions(m: Mentions, query: str) -> Mentions:
    u_frames, u_paths = universal.extract_universal_mentions(query)
    # C# / TypeScript / Java interface-to-concrete expansion: `IMapper` -> also match `Mapper`
    extra_idents: dict[str, int] = dict(m.idents)
    extra_code: set[str] = set(m.code_idents)
    iface_added = False
    for ident, cnt in list(m.idents.items()):
        if len(ident) >= 4 and ident[0] == "I" and ident[1].isupper() and ident[2].islower():
            concrete = ident[1:]
            if concrete not in extra_idents:
                extra_idents[concrete] = cnt
                iface_added = True
            if ident in m.code_idents and concrete not in extra_code:
                extra_code.add(concrete)
                iface_added = True
    if not u_frames and not u_paths and not iface_added:
        return m
    frame_paths = tuple(dict.fromkeys((*m.frame_paths, *(p for p, _ in u_frames))))
    frame_names = m.frame_names | frozenset(n for _, n in u_frames if n)
    py_paths = tuple(dict.fromkeys((*m.py_paths, *u_paths)))
    last_frame = m.last_frame or (u_frames[-1] if u_frames else None)
    return Mentions(
        idents=Counter(extra_idents),
        code_idents=frozenset(extra_code),
        dotted=m.dotted,
        frame_names=frame_names,
        frame_paths=frame_paths,
        py_paths=py_paths,
        last_frame=last_frame,
        multilang=m.multilang,
    )


def _blend_ce(order: np.ndarray, ce_scores: np.ndarray, depth: int, weight: float) -> np.ndarray:
    n = min(depth, len(order), len(ce_scores))
    if n < 2:
        return order
    base = np.array([-np.log1p(i + 1) for i in range(n)], dtype=np.float64)
    ce = np.asarray(ce_scores[:n], dtype=np.float64)
    b_std = float(base.std())
    c_std = float(ce.std())
    bz = (base - base.mean()) / b_std if b_std > 0 else np.zeros(n)
    cz = (ce - ce.mean()) / c_std if c_std > 0 else np.zeros(n)
    comb = bz + weight * cz
    perm = np.argsort(-comb, kind="stable")
    return np.concatenate([order[:n][perm], order[n:]])


@dataclass(slots=True)
class LocalEngine:
    """Incremental offline bug localizer for any local repository directory."""

    root: Path
    assets_dir: Path = field(default_factory=default_assets_dir)
    use_semantic: bool = True
    persist_cache: bool = True
    rerank_adapter: Path | None = None
    rerank_depth: int = 50
    onnx_model: Path | None = None
    dense_encoder: Any = None
    dense_cache: dict[bytes, np.ndarray] = field(default_factory=dict, repr=False)
    ann: str = field(default_factory=default_ann_mode)
    ann_threshold: int = field(default_factory=default_ann_threshold)
    ann_recall: float = 0.98
    multi_view: bool = True
    _ann_backend: Any = field(default=None, init=False, repr=False)
    _sig_vectors: dict[bytes, np.ndarray] = field(default_factory=dict, init=False, repr=False)
    _ranker: dict[str, Any] | None = field(default=None, init=False, repr=False)
    _confidence: dict[str, Any] | None = field(default=None, init=False, repr=False)
    _static: LocalStaticModel | None = field(default=None, init=False, repr=False)
    _static_loaded: bool = field(default=False, init=False, repr=False)
    _onnx: Any = field(default=None, init=False, repr=False)
    _onnx_loaded: bool = field(default=False, init=False, repr=False)
    _onnx_vectors: dict[bytes, np.ndarray] = field(default_factory=dict, init=False, repr=False)
    _ce: Any = field(default=None, init=False, repr=False)
    _ce_loaded: bool = field(default=False, init=False, repr=False)
    _disk_cache: _LocalDiskCache | None = field(default=None, init=False, repr=False)
    _disk_loaded: bool = field(default=False, init=False, repr=False)
    _parsed_files: dict[str, _ParsedFile] = field(default_factory=dict, init=False, repr=False)
    _unit_vectors: dict[bytes, np.ndarray] = field(default_factory=dict, init=False, repr=False)
    _vocab: Vocab = field(default_factory=Vocab, init=False, repr=False)
    _view: _SnapshotView | None = field(default=None, init=False, repr=False)
    _view_signature: tuple[Any, ...] | None = field(default=None, init=False, repr=False)
    _file_list_cache: dict[tuple[Any, ...], tuple[float, tuple[int, int] | None, list[str]]] = (
        field(default_factory=dict, init=False, repr=False)
    )
    _git_intel: LocalGitIntel | None = field(default=None, init=False, repr=False)
    _last_stats: dict[str, int] = field(default_factory=dict, init=False, repr=False)
    _sync_lock: threading.RLock = field(default_factory=threading.RLock, init=False, repr=False)
    _state_lock: threading.RLock = field(default_factory=threading.RLock, init=False, repr=False)
    _watch_stop: threading.Event | None = field(default=None, init=False, repr=False)
    _watch_thread: threading.Thread | None = field(default=None, init=False, repr=False)
    _watch_backend: str = field(default="none", init=False, repr=False)

    def __post_init__(self) -> None:
        self.root = self.root.resolve()
        self.assets_dir = self.assets_dir.resolve()

    def __enter__(self) -> LocalEngine:
        return self

    def __exit__(self, *_exc: Any) -> None:
        self.close()

    def _git(self) -> LocalGitIntel:
        with self._state_lock:
            if self._git_intel is None:
                self._git_intel = LocalGitIntel(self.root)
            return self._git_intel

    def start_watcher(
        self,
        *,
        interval: float = 2.0,
        include_tests: bool = False,
        prefer_native: bool = True,
    ) -> str:
        """Keep the incremental index warm in a background daemon thread (ideal for MCP).

        Uses OS filesystem events via optional ``watchfiles`` when installed, falling back
        seamlessly to a zero-dependency polling thread otherwise.
        """
        if self._watch_thread is not None and self._watch_thread.is_alive():
            return self._watch_backend
        stop = threading.Event()
        self._watch_stop = stop

        watchfiles_mod: Any = None
        if prefer_native:
            with contextlib.suppress(ImportError):
                import watchfiles as watchfiles_mod  # type: ignore[import-not-found]

        if watchfiles_mod is not None:
            self._watch_backend = "watchfiles"
            debounce_ms = max(100, int(interval * 250))

            def _watch_filter(_change: Any, path_str: str) -> bool:
                try:
                    rel_parts = Path(path_str).resolve().relative_to(self.root).parts
                except ValueError:
                    return False
                return not any(
                    part in _SKIP_DIRS or part.startswith(".") for part in rel_parts[:-1]
                )

            def _native_loop() -> None:
                try:
                    for _changes in watchfiles_mod.watch(
                        self.root,
                        stop_event=stop,
                        debounce=debounce_ms,
                        watch_filter=_watch_filter,
                    ):
                        if stop.is_set():
                            break
                        with contextlib.suppress(Exception):
                            with self._state_lock:
                                self._file_list_cache.clear()
                            self.sync(include_tests=include_tests, force_refresh=True)
                except Exception:
                    # If the OS watcher fails (e.g. inotify limit), fall back to polling cleanly.
                    self._watch_backend = "polling"
                    while not stop.wait(max(0.25, interval)):
                        with contextlib.suppress(Exception):
                            self.sync(include_tests=include_tests)

            t = threading.Thread(target=_native_loop, name="allfather-watch-native", daemon=True)
            self._watch_thread = t
            t.start()
            return self._watch_backend

        self._watch_backend = "polling"

        def _poll_loop() -> None:
            while not stop.wait(max(0.25, interval)):
                with contextlib.suppress(Exception):
                    self.sync(include_tests=include_tests)

        t = threading.Thread(target=_poll_loop, name="allfather-watch-poll", daemon=True)
        self._watch_thread = t
        t.start()
        return self._watch_backend

    def stop_watcher(self) -> None:
        if self._watch_stop is not None:
            self._watch_stop.set()
            self._watch_stop = None
        if self._watch_thread is not None:
            self._watch_thread.join(timeout=2.0)
            self._watch_thread = None
        self._watch_backend = "none"

    def close(self) -> None:
        self.stop_watcher()
        if self._disk_cache is not None:
            self._disk_cache.close()
            self._disk_cache = None

    def _get_onnx_encoder(self) -> Any:
        if self.onnx_model is None:
            return None
        with self._state_lock:
            if not self._onnx_loaded:
                self._onnx_loaded = True
                try:
                    from allfather.search.onnx_dense import OnnxDenseEncoder

                    self._onnx = OnnxDenseEncoder(self.onnx_model)
                except Exception:
                    self._onnx = None
            return self._onnx

    def _get_reranker(self) -> Any:
        if self.rerank_adapter is None:
            return None
        with self._state_lock:
            if not self._ce_loaded:
                self._ce_loaded = True
                try:
                    import torch

                    from allfather.rank.cross_encoder import CrossEncoder

                    device = (
                        "cuda"
                        if torch.cuda.is_available()
                        else "mps"
                        if getattr(torch.backends, "mps", None)
                        and torch.backends.mps.is_available()
                        else "cpu"
                    )
                    self._ce = CrossEncoder(adapter=self.rerank_adapter, device=device)
                except Exception:
                    self._ce = None
            return self._ce

    def _get_disk_cache(self) -> _LocalDiskCache | None:
        if not self.persist_cache:
            return None
        with self._state_lock:
            if not self._disk_loaded:
                self._disk_loaded = True
                self._disk_cache = _LocalDiskCache(_default_local_cache_path(self.root))
            return self._disk_cache

    def _git_index_sig(self) -> tuple[int, int] | None:
        idx = self.root / ".git" / "index"
        try:
            st = os.stat(idx)
            return (st.st_mtime_ns, st.st_size)
        except OSError:
            return None

    def _cached_repo_files(
        self, languages: frozenset[str], scope: str | None, *, force_refresh: bool = False
    ) -> list[str]:
        key = (languages, scope or "")
        git_sig = self._git_index_sig()
        now = time.monotonic()
        with self._state_lock:
            if not force_refresh and key in self._file_list_cache:
                cached_at, cached_git_sig, cached_paths = self._file_list_cache[key]
                if git_sig is not None and cached_git_sig == git_sig and (now - cached_at) < 5.0:
                    return list(cached_paths)
                if git_sig is None and (now - cached_at) < 2.0:
                    return list(cached_paths)
        paths = _list_repo_files(self.root, languages, scope)
        with self._state_lock:
            self._file_list_cache[key] = (now, git_sig, paths)
        return list(paths)

    def _load_models(self) -> None:
        if self._ranker is None:
            ranker_path = self.assets_dir / "ranker.json"
            if ranker_path.is_file():
                self._ranker = json.loads(ranker_path.read_text(encoding="utf-8"))
        if self._confidence is None:
            conf_path = self.assets_dir / "confidence.json"
            if conf_path.is_file():
                self._confidence = json.loads(conf_path.read_text(encoding="utf-8"))
        if self.use_semantic and not self._static_loaded:
            self._static_loaded = True
            static_path = self.assets_dir / "static-model.bin"
            if static_path.is_file():
                self._static = LocalStaticModel(static_path)

    def _languages(self) -> frozenset[str]:
        self._load_models()
        if self._ranker and self._ranker.get("meta", {}).get("languages"):
            return frozenset(self._ranker["meta"]["languages"])
        return frozenset(multi.EXTENSIONS.values())

    def sync(
        self,
        *,
        include_tests: bool = False,
        scope: str | None = None,
        force_refresh: bool = False,
    ) -> tuple[_SnapshotView, float]:
        """Incrementally synchronize the index with the current working tree on disk."""
        with self._sync_lock:
            return self._sync_unlocked(
                include_tests=include_tests, scope=scope, force_refresh=force_refresh
            )

    def _sync_unlocked(
        self,
        *,
        include_tests: bool = False,
        scope: str | None = None,
        force_refresh: bool = False,
    ) -> tuple[_SnapshotView, float]:
        t0 = time.perf_counter()
        self._load_models()
        languages = self._languages()
        all_paths = self._cached_repo_files(languages, scope, force_refresh=force_refresh)
        selected = (
            all_paths
            if include_tests
            else [p for p in all_paths if not universal.is_universal_test_path(p)]
        )
        if not selected and all_paths:
            selected = all_paths

        disk = self._get_disk_cache()
        root_prefix = str(self.root) + os.sep
        reparsed = 0
        reused = 0
        newly_parsed: list[tuple[str, _ParsedFile]] = []
        file_sigs: list[tuple[str, int, int]] = []
        active_files: list[tuple[str, _ParsedFile]] = []
        resolved: list[tuple[str, _ParsedFile] | None] = [None] * len(selected)
        to_parse: list[tuple[int, str, os.stat_result]] = []

        for idx, rel in enumerate(selected):
            full_str = root_prefix + (rel.replace("/", os.sep) if os.sep != "/" else rel)
            try:
                st = os.stat(full_str)
            except OSError:
                continue
            cached = self._parsed_files.get(rel)
            if (
                cached is not None
                and cached.mtime_ns == st.st_mtime_ns
                and cached.size == st.st_size
            ):
                reused += 1
                resolved[idx] = (rel, cached)
            else:
                from_disk = (
                    disk.get_file(rel, st.st_mtime_ns, st.st_size) if disk is not None else None
                )
                if from_disk is not None:
                    self._parsed_files[rel] = from_disk
                    reused += 1
                    resolved[idx] = (rel, from_disk)
                else:
                    to_parse.append((idx, rel, st))

        if to_parse:
            if len(to_parse) >= 24:
                max_workers = min(8, os.cpu_count() or 4)
                with ThreadPoolExecutor(max_workers=max_workers) as pool:
                    parsed_items = list(
                        pool.map(
                            lambda item: _parse_local_file(self.root, item[1], item[2]), to_parse
                        )
                    )
            else:
                parsed_items = [_parse_local_file(self.root, rel, st) for _, rel, st in to_parse]

            for (idx, rel, _), parsed in zip(to_parse, parsed_items, strict=True):
                if parsed is None:
                    self._parsed_files.pop(rel, None)
                    continue
                self._parsed_files[rel] = parsed
                newly_parsed.append((rel, parsed))
                resolved[idx] = (rel, parsed)
                reparsed += 1

        for item in resolved:
            if item is None:
                continue
            rel, parsed = item
            if parsed.units or parsed.module_unit is not None:
                active_files.append((rel, parsed))
                file_sigs.append((rel, parsed.mtime_ns, parsed.size))

        if newly_parsed and disk is not None:
            disk.put_files(newly_parsed)

        static_sig: tuple[int, int] | None = None
        if self._static is not None:
            try:
                st_mod = os.stat(self.assets_dir / "static-model.bin")
                static_sig = (st_mod.st_mtime_ns, st_mod.st_size)
            except OSError:
                static_sig = (0, 0)

        sig = (
            include_tests,
            scope or "",
            tuple(file_sigs),
            static_sig,
            self.ann,
            self.ann_threshold,
            self.ann_recall,
        )
        if self._view is not None and self._view_signature == sig:
            self._last_stats = {
                "files_reparsed": 0,
                "files_reused": reused,
                "units_embedded": 0,
            }
            return self._view, (time.perf_counter() - t0) * 1000.0

        sig_digest = hashlib.blake2b(
            repr(sig).encode("utf-8", "replace"), digest_size=12
        ).hexdigest()
        snap_path = (
            _snapshot_cache_path(self.root, include_tests=include_tests, scope=scope)
            if self.persist_cache
            else None
        )
        if snap_path is not None and snap_path.is_file() and reparsed == 0:
            try:
                loaded = _load_snapshot_cache(snap_path, sig_digest)
                if loaded is not None:
                    self._vocab, view = loaded
                    self._view = view
                    self._view_signature = sig
                    self._last_stats = {
                        "files_reparsed": 0,
                        "files_reused": reused,
                        "units_embedded": 0,
                        "snapshot_cache_hit": 1,
                    }
                    return view, (time.perf_counter() - t0) * 1000.0
            except Exception:
                pass

        units: list[LocalUnit] = []
        module_units: list[LocalUnit] = []
        files: list[str] = []
        file_of_list: list[int] = []
        doc_vecs: list[TermVec] = []
        path_vecs: list[TermVec] = []
        names: Counter[str] = Counter()
        raw_imports: dict[str, tuple[str, ...]] = {}
        refs_by_file: dict[str, tuple[tuple[str, int, str], ...]] = {}

        for rel, parsed in active_files:
            raw_imports[rel] = parsed.imports
            refs_by_file[rel] = parsed.refs
            if parsed.module_unit is not None:
                module_units.append(parsed.module_unit)
            if not parsed.units:
                continue
            file_idx = len(files)
            files.append(rel)
            path_vecs.append(self._vocab.vectorize(parsed.path_terms))
            for u, tc in zip(parsed.units, parsed.term_counts, strict=True):
                units.append(u)
                file_of_list.append(file_idx)
                doc_vecs.append(self._vocab.vectorize(tc))
                names[u.qualname.rsplit(".", 1)[-1]] += 1

        all_active_paths = [rel for rel, _ in active_files]
        imports_by_file, imported_by_file = _build_import_graph(all_active_paths, raw_imports)

        n_docs = len(units)
        n_terms = len(self._vocab)
        file_of_doc = np.array(file_of_list, dtype=np.int64)
        if n_docs:
            content = tf_matrix(doc_vecs, n_terms)
            doc_file = sp.csr_matrix(
                (np.ones(n_docs, np.float32), (np.arange(n_docs), file_of_doc)),
                shape=(n_docs, len(files)),
            )
            tf = content + doc_file @ tf_matrix(path_vecs, n_terms)
        else:
            tf = sp.csc_matrix((0, max(n_terms, 1)), dtype=np.float32)

        bm25 = BM25Index(tf, BM25Params())
        graph = _build_call_graph(units, file_of_doc)
        graph_csc = graph.tocsc()

        embedded_new = 0
        embeddings: np.ndarray | None = None
        if self._static is not None and n_docs:
            unknown_keys = list(
                dict.fromkeys(u.key for u in units if u.key not in self._unit_vectors)
            )
            if unknown_keys and disk is not None:
                self._unit_vectors.update(disk.get_vectors(unknown_keys, self._static.dim))
            missing_keys: list[bytes] = []
            missing_texts: list[str] = []
            seen_missing: set[bytes] = set()
            for u in units:
                if u.key not in self._unit_vectors and u.key not in seen_missing:
                    seen_missing.add(u.key)
                    missing_keys.append(u.key)
                    missing_texts.append(_unit_text(u.qualname, u.text))
            if missing_keys:
                vecs = self._static.encode(missing_texts)
                new_vecs: list[tuple[bytes, np.ndarray]] = []
                for key, vec in zip(missing_keys, vecs, strict=True):
                    self._unit_vectors[key] = vec
                    new_vecs.append((key, vec))
                if disk is not None:
                    disk.put_vectors(new_vecs)
                embedded_new = len(missing_keys)
            embeddings = np.vstack([self._unit_vectors[u.key] for u in units]).astype(np.float32)

        ann_index: EpzeroVectorIndex | None = None
        if embeddings is not None and n_docs >= 2:
            want_ann = self.ann == "epzero" or (self.ann == "auto" and n_docs >= self.ann_threshold)
            if want_ann:
                epz_path: Path | None = None
                if self.persist_cache:
                    sig_hash = hashlib.blake2b(
                        repr(sig).encode("utf-8", "replace"), digest_size=8
                    ).hexdigest()
                    epz_path = _default_local_cache_path(self.root).with_suffix(f".{sig_hash}.epz")
                    ann_index = EpzeroVectorIndex.load(
                        epz_path,
                        size=n_docs,
                        dim=int(embeddings.shape[1]),
                        recall=self.ann_recall,
                        backend=self._ann_backend,
                    )
                if ann_index is None:
                    ann_index = EpzeroVectorIndex.build(
                        embeddings,
                        metric="cosine",
                        recall=self.ann_recall,
                        backend=self._ann_backend,
                    )
                    if ann_index is not None and epz_path is not None and ann_index.save(epz_path):
                        cache_stem = _default_local_cache_path(self.root).stem
                        for sibling in epz_path.parent.glob(f"{cache_stem}.*.epz"):
                            if sibling.name != epz_path.name:
                                with contextlib.suppress(OSError):
                                    sibling.unlink()

        ids = [u.id for u in units]
        view = _SnapshotView(
            ids=ids,
            index=bm25,
            file_of_doc=file_of_doc,
            files=files,
            units=units,
            names=names,
            graph=graph,
            graph_csc=graph_csc,
            embeddings=embeddings,
            id_to_row={uid: idx for idx, uid in enumerate(ids)},
            module_units=module_units,
            imports_by_file=imports_by_file,
            imported_by_file=imported_by_file,
            raw_imports_by_file=raw_imports,
            refs_by_file=refs_by_file,
            ann_index=ann_index,
        )
        self._view = view
        self._view_signature = sig
        self._last_stats = {
            "files_reparsed": reparsed,
            "files_reused": reused,
            "units_embedded": embedded_new,
        }
        if snap_path is not None and n_docs >= 32 and ann_index is None:
            with contextlib.suppress(Exception):
                _save_snapshot_cache(snap_path, sig_digest, self._vocab, view)
        return view, (time.perf_counter() - t0) * 1000.0

    def status(self, *, include_tests: bool = False, scope: str | None = None) -> dict[str, Any]:
        view, index_ms = self.sync(include_tests=include_tests, scope=scope)
        lang_counts = Counter(
            universal.detect_language(f, allow_tier3=True) or "unknown" for f in view.files
        )
        from allfather.parsing.tier2_ast import installed_tier2_grammars

        return {
            "root": str(self.root),
            "files_indexed": len(view.files),
            "units_indexed": len(view.units),
            "languages": dict(lang_counts.most_common()),
            "tier2_ast_grammars": installed_tier2_grammars(),
            "semantic_ready": self._static is not None,
            "ann_backend": "epzero" if view.ann_index is not None else "exact",
            "multi_view_backend": (
                "off"
                if not self.multi_view
                else (
                    "epzero"
                    if (view.multi_vector_index is not None and view.multi_vector_index.is_native)
                    or (
                        self.ann != "exact"
                        and (self._ann_backend is not None or epzero_available())
                    )
                    else "numpy"
                )
            ),
            "ranker_ready": self._ranker is not None,
            "confidence_ready": self._confidence is not None,
            "reranker_ready": self.rerank_adapter is not None,
            "watcher_running": bool(self._watch_thread and self._watch_thread.is_alive()),
            "watcher_backend": self._watch_backend,
            "index_ms": round(index_ms, 1),
            **self._last_stats,
        }

    def locate(
        self,
        query: str,
        *,
        top_k_results: int = 10,
        include_tests: bool = False,
        scope: str | None = None,
        include_text: bool = False,
        listwise: bool = False,
        boost_history: bool = False,
        cluster: bool = False,
    ) -> LocateResult:
        view, index_ms = self.sync(include_tests=include_tests, scope=scope)
        t0 = time.perf_counter()
        if not view.units or not query.strip():
            diag = Diagnostics(
                confidence=None,
                confidence_band="too_short",
                top1_top2_margin=0.0,
                lexical_semantic_agreement=None,
                mention_coverage=None,
                mentioned_symbols=0,
                resolved_mentions=0,
                file_dispersion=0,
                pool_size=0,
                guidance="No matching functions found in the indexed repository.",
            )
            return LocateResult(
                root=str(self.root),
                stage="empty",
                query_chars=len(query),
                files_indexed=len(view.files),
                units_indexed=len(view.units),
                index_ms=index_ms,
                query_ms=(time.perf_counter() - t0) * 1000.0,
                hits=(),
                files=(),
                diagnostics=diag,
            )

        title, code = issue_fields(query)
        with self._sync_lock:
            q_vec = self._vocab.lookup(code_counts(query))
            t_vec = self._vocab.lookup(code_counts(title))
            c_vec = self._vocab.lookup(code_counts(code)) if code else None
        lex = view.index.scores(q_vec)
        title_lex = view.index.scores(t_vec)
        code_lex = (
            view.index.scores(c_vec) if c_vec is not None else np.zeros(len(view.units), np.float32)
        )

        sem: np.ndarray | None = None
        title_sem: np.ndarray | None = None
        if self._static is not None and view.embeddings is not None:
            qvecs = self._static.encode([query, title])
            if view.ann_index is not None:
                n_u = len(view.units)
                q_idx, q_sim = view.ann_index.search(
                    qvecs[0], k=min(256, n_u), vectors=view.embeddings
                )
                t_idx, t_sim = view.ann_index.search(
                    qvecs[1], k=min(128, n_u), vectors=view.embeddings
                )
                lex_cands = set(top_k(lex, min(150, n_u)).tolist())
                lex_cands.update(top_k(title_lex, min(40, n_u)).tolist())
                if code:
                    lex_cands.update(top_k(code_lex, min(40, n_u)).tolist())
                union_idx = np.array(
                    sorted(lex_cands | set(q_idx.tolist()) | set(t_idx.tolist())), dtype=np.int64
                )
                sem = np.full(n_u, -1.0, dtype=np.float32)
                title_sem = np.full(n_u, -1.0, dtype=np.float32)
                if len(union_idx):
                    sub = view.embeddings[union_idx]
                    sem[union_idx] = (sub @ qvecs[0]).astype(np.float32)
                    title_sem[union_idx] = (sub @ qvecs[1]).astype(np.float32)
            else:
                sem = (view.embeddings @ qvecs[0]).astype(np.float32)
                title_sem = (view.embeddings @ qvecs[1]).astype(np.float32)

            # Multi-view MaxSim recovery: prevent long functions from diluting signature/error-literal matches.
            if self.multi_view and len(view.units):
                mv_cands = set(top_k(lex, min(150, len(view.units))).tolist())
                mv_cands.update(top_k(sem, min(120, len(view.units))).tolist())
                with self._state_lock:
                    mv_missing = [
                        i
                        for i in mv_cands
                        if view.units[i].key not in self._sig_vectors
                        and (view.units[i].end_line - view.units[i].start_line) >= 12
                    ]
                if mv_missing:
                    mv_texts = [_signature_view_text(view.units[i]) for i in mv_missing]
                    mv_vecs = self._static.encode(mv_texts)
                    with self._state_lock:
                        for row_i, u_idx in enumerate(mv_missing):
                            self._sig_vectors[view.units[u_idx].key] = mv_vecs[row_i]
                with self._state_lock:
                    sig_snapshot = {
                        i: sv
                        for i in sorted(mv_cands)
                        if (sv := self._sig_vectors.get(view.units[i].key)) is not None
                    }
                if sig_snapshot:
                    use_native_mv = self.ann != "exact" and (
                        self._ann_backend is not None or epzero_available()
                    )
                    if use_native_mv:
                        mv_rows = list(sig_snapshot.keys())
                        with self._state_lock:
                            mv_index = view.multi_vector_index
                            if mv_index is None:
                                mv_index = EpzeroMultiVectorIndex.create(
                                    int(view.embeddings.shape[1]),
                                    metric="ip",
                                    backend=self._ann_backend,
                                )
                                view.multi_vector_index = mv_index
                            for i in mv_rows:
                                if not mv_index.has_doc(i):
                                    mv_index.add(
                                        i, np.vstack([view.embeddings[i], sig_snapshot[i]])
                                    )
                            pairs = mv_index.snapshot_views(mv_rows)
                        mv_q, mv_t = mv_index.score_view_pairs(pairs, np.asarray(qvecs[:2])).T
                        for pos, i in enumerate(mv_rows):
                            mq = float(mv_q[pos])
                            if mq > float(sem[i]) + 1e-6:
                                sem[i] = np.float32(0.70 * float(sem[i]) + 0.30 * mq)
                            mt = float(mv_t[pos])
                            if mt > float(title_sem[i]) + 1e-6:
                                title_sem[i] = np.float32(0.70 * float(title_sem[i]) + 0.30 * mt)
                    else:
                        for i, sv in sig_snapshot.items():
                            s_q = float(sv @ qvecs[0])
                            if s_q > float(sem[i]) + 1e-6:
                                sem[i] = np.float32(0.70 * float(sem[i]) + 0.30 * s_q)
                            s_t = float(sv @ qvecs[1])
                            if s_t > float(title_sem[i]) + 1e-6:
                                title_sem[i] = np.float32(0.70 * float(title_sem[i]) + 0.30 * s_t)

        onnx_enc = self._get_onnx_encoder()
        if onnx_enc is not None and view.units:
            cand_rows = set(top_k(lex, min(120, len(view.units))).tolist())
            if sem is not None:
                cand_rows.update(top_k(sem, min(120, len(view.units))).tolist())
            with self._state_lock:
                missing_idx = [i for i in cand_rows if view.units[i].key not in self._onnx_vectors]
            if missing_idx:
                texts = [
                    _unit_text(view.units[i].qualname, view.units[i].text) for i in missing_idx
                ]
                vecs = onnx_enc.encode(texts)
                with self._state_lock:
                    for row_i, u_idx in enumerate(missing_idx):
                        self._onnx_vectors[view.units[u_idx].key] = vecs[row_i]
            oq = onnx_enc.encode([query, title])
            if oq.shape[0] == 2 and oq.shape[1] > 0:
                if sem is None:
                    sem = np.zeros(len(view.units), dtype=np.float32)
                if title_sem is None:
                    title_sem = np.zeros(len(view.units), dtype=np.float32)
                with self._state_lock:
                    onnx_snapshot = {
                        i: self._onnx_vectors.get(view.units[i].key) for i in cand_rows
                    }
                for i, v in onnx_snapshot.items():
                    if v is not None and v.shape[0] == oq.shape[1]:
                        sem[i] = float(0.5 * sem[i] + 0.5 * float(v @ oq[0]))
                        title_sem[i] = float(0.5 * title_sem[i] + 0.5 * float(v @ oq[1]))

        # Full-repo contextual neural dense Stage-1 retrieval (e.g. jina-code-embeddings-0.5b)
        if self.dense_encoder is not None and view.units:
            missing_keys: list[bytes] = []
            missing_texts: list[str] = []
            seen_missing: set[bytes] = set()
            with self._state_lock:
                for u in view.units:
                    if u.key not in self.dense_cache and u.key not in seen_missing:
                        seen_missing.add(u.key)
                        missing_keys.append(u.key)
                        missing_texts.append(f"{u.path}::{u.qualname}\n{u.text}")
            if missing_keys:
                d_vecs = self.dense_encoder.encode_documents(missing_texts)
                with self._state_lock:
                    for key, vec in zip(missing_keys, d_vecs, strict=True):
                        self.dense_cache[key] = np.asarray(vec, dtype=np.float16)
            with self._state_lock:
                d_mat = np.vstack([self.dense_cache[u.key] for u in view.units]).astype(np.float32)
            dq = np.asarray(self.dense_encoder.encode_query(query), dtype=np.float32).reshape(-1)
            dt = np.asarray(self.dense_encoder.encode_query(title), dtype=np.float32).reshape(-1)
            d_sem = (d_mat @ dq).astype(np.float32)
            d_tsem = (d_mat @ dt).astype(np.float32)
            if sem is None or title_sem is None:
                sem, title_sem = d_sem, d_tsem
            else:
                sem = (0.25 * sem + 0.75 * d_sem).astype(np.float32)
                title_sem = (0.25 * title_sem + 0.75 * d_tsem).astype(np.float32)

        multilang = bool(self._ranker and self._ranker.get("meta", {}).get("multilang", True))
        mentions = _enrich_universal_mentions(Mentions.parse(query, multilang=multilang), query)

        use_semantic_stage = (
            self._ranker is not None
            and "semantic" in self._ranker
            and sem is not None
            and title_sem is not None
        )
        wide_budgets = (
            {"bm25": 150, "title": 30, "code": 30, "files": 10, "sem": 100, "title_sem": 40}
            if (self.dense_encoder is not None or self.rerank_adapter is not None)
            else None
        )
        rows, X = extract(
            view,
            lex,
            title_lex,
            code_lex,
            mentions,
            view.names,
            sem if use_semantic_stage else None,
            title_sem if use_semantic_stage else None,
            budgets=wide_budgets,
        )

        if self._ranker is not None and len(rows):
            stage_name = "semantic" if use_semantic_stage else "instant"
            stage = self._ranker[stage_name]
            scores = predict_many(stage, X).astype(np.float64, copy=True)
            if boost_history:
                hist_commits = self._git().similar_commits(query, limit=6)
                file_bonus: dict[str, float] = {}
                for c in hist_commits:
                    if not c.get("is_fix") or float(c.get("score", 0.0)) < 0.2:
                        continue
                    bonus = 0.45 * float(c["score"])
                    for fpath in c.get("files") or ():
                        file_bonus[fpath] = max(file_bonus.get(fpath, 0.0), bonus)
                if file_bonus:
                    for pos, doc_row in enumerate(rows):
                        b = file_bonus.get(view.units[int(doc_row)].path, 0.0)
                        if b > 0:
                            scores[pos] += b
            order = np.argsort(-scores, kind="stable")
            ce = self._get_reranker()
            ce_by_pos: dict[int, float] = {}
            if ce is not None and len(order) >= 2:
                head_n = min(self.rerank_depth, len(order))
                head_positions = [int(p) for p in order[:head_n]]
                # Pre-rerank cluster expansion: include 1-hop call/import siblings of top-3
                # in the Stage-3 pool BEFORE scoring so Qwen3-Reranker judges them without evicting top-10.
                if cluster and len(order) > head_n:
                    row_to_pos = {int(r): p for p, r in enumerate(rows)}
                    head_set = set(head_positions)
                    extra_pos: list[int] = []
                    for anchor_p in head_positions[:3]:
                        anchor_row = int(rows[anchor_p])
                        for nr in list(view.graph.getrow(anchor_row).indices) + list(
                            view.graph_csc.getcol(anchor_row).indices
                        ):
                            p = row_to_pos.get(int(nr))
                            if p is not None and p not in head_set and p not in extra_pos:
                                extra_pos.append(p)
                                if len(extra_pos) >= 12:
                                    break
                        if len(extra_pos) >= 12:
                            break
                    if extra_pos:
                        head_positions.extend(extra_pos)
                        rest_order = [int(p) for p in order if int(p) not in set(head_positions)]
                        order = np.array(head_positions + rest_order, dtype=order.dtype)
                        head_n = len(head_positions)

                use_path_prefix = (
                    self.rerank_adapter is not None
                    and "universal" in str(self.rerank_adapter).lower()
                )
                docs = [
                    (
                        f"{view.units[int(rows[p])].path}::{view.units[int(rows[p])].qualname}\n"
                        f"{view.units[int(rows[p])].text}"
                        if use_path_prefix
                        else _unit_text(
                            view.units[int(rows[p])].qualname, view.units[int(rows[p])].text
                        )
                    )
                    for p in head_positions
                ]
                ce_scores = ce.score(query, docs)
                for p, cs in zip(head_positions, ce_scores, strict=True):
                    ce_by_pos[p] = float(cs)
                top_langs = [
                    universal.detect_language(view.units[int(rows[p])].path, allow_tier3=True)
                    for p in head_positions
                ]
                py_share = sum(1 for lg in top_langs if lg == multi.PYTHON) / max(1, len(top_langs))
                weight = 1.0 if py_share > 0.5 else 2.0
                order = _blend_ce(order, ce_scores, head_n, weight)
                stage_name = "rerank"
            elif cluster and len(order) >= 5:
                # Deterministic multi-file cluster expansion: promote tightly coupled call/import/co-change
                # siblings of top-1 from the candidate pool into the top-10 shortlist.
                anchor_row = int(rows[order[0]])
                anchor_path = view.units[anchor_row].path
                row_to_pos = {int(r): p for p, r in enumerate(rows)}
                top_set = {int(order[i]) for i in range(min(top_k_results, len(order)))}
                coupled_pos: list[int] = []
                # 1-hop callers & callees of anchor
                neighbor_rows = list(view.graph.getrow(anchor_row).indices) + list(
                    view.graph_csc.getcol(anchor_row).indices
                )
                for nr in neighbor_rows:
                    p = row_to_pos.get(int(nr))
                    if p is not None and p not in top_set and p not in coupled_pos:
                        coupled_pos.append(p)
                # Direct import / header-impl siblings + co-changed files
                sibling_files = set(view.imports_by_file.get(anchor_path, ())) | set(
                    view.imported_by_file.get(anchor_path, ())
                )
                for partner in self._git().co_changes(anchor_path, limit=4, include_tests=False):
                    sibling_files.add(partner.path)
                for p in order[top_k_results : min(len(order), 40)]:
                    if (
                        view.units[int(rows[int(p)])].path in sibling_files
                        and int(p) not in coupled_pos
                    ):
                        coupled_pos.append(int(p))
                if coupled_pos:
                    promote = coupled_pos[:2]
                    remaining = [int(p) for p in order if int(p) not in set(promote)]
                    insert_at = min(3, len(remaining))
                    order = np.array(
                        remaining[:insert_at] + promote + remaining[insert_at:], dtype=order.dtype
                    )
            explanations = _explain_candidates(
                stage, X, scores, order[: min(top_k_results, len(order))].tolist()
            )
        else:
            stage_name = "bm25"
            stage = None
            ce_by_pos = {}
            rows = top_k(lex, max(top_k_results, 50))
            scores = lex[rows].astype(np.float64)
            order = np.arange(len(rows))
            explanations = [() for _ in range(min(top_k_results, len(order)))]

        graph = view.graph
        graph_t = view.graph_csc
        hits: list[HitExplanation] = []
        for rank_idx, pos in enumerate(order[:top_k_results]):
            doc_row = int(rows[pos])
            unit = view.units[doc_row]
            callee_ids = tuple(view.ids[int(c)] for c in graph.getrow(doc_row).indices[:8])
            caller_ids = tuple(view.ids[int(c)] for c in graph_t.getcol(doc_row).indices[:8])
            reasons = _reasons_for_row(X[pos], FEATURES) if stage is not None else ()
            hits.append(
                HitExplanation(
                    id=unit.id,
                    path=unit.path,
                    qualname=unit.qualname,
                    kind=unit.kind,
                    start_line=unit.start_line,
                    end_line=unit.end_line,
                    score=float(scores[pos]),
                    bm25=float(lex[doc_row]),
                    semantic=float(sem[doc_row]) if sem is not None else None,
                    reasons=reasons,
                    why=explanations[rank_idx] if rank_idx < len(explanations) else (),
                    callers=caller_ids,
                    callees=callee_ids,
                    text=unit.text if include_text else None,
                )
            )

        file_hits: list[FileHit] = []
        if (
            self._ranker is not None
            and "file" in self._ranker
            and use_semantic_stage
            and sem is not None
            and title_sem is not None
            and len(rows)
        ):
            frows, XF = file_features(
                view, lex, title_lex, code_lex, sem, title_sem, mentions, rows, X, scores
            )
            fscores = predict_many(self._ranker["file"], XF)
            funcs_by_file: dict[str, list[str]] = {}
            for pos in order:
                u = view.units[int(rows[pos])]
                funcs_by_file.setdefault(u.path, []).append(u.qualname)
            if ce_by_pos:
                # Propagate Stage-3 Cross-Encoder reranking into file rankings using scale-free
                # log-rank scores across ALL reranked positions (never truncating at 30 functions or
                # letting sharp fine-tuned logits override Stage-2 file recall).
                base_file_score: dict[str, float] = {
                    view.files[int(frows[i])]: float(fscores[i]) for i in range(len(frows))
                }
                ce_file_best: dict[str, float] = {}
                for rank_i, pos in enumerate(order):
                    p_int = int(pos)
                    if p_int in ce_by_pos:
                        fpath = view.units[int(rows[p_int])].path
                        val = -math.log1p(rank_i + 1)
                        if fpath not in ce_file_best or val > ce_file_best[fpath]:
                            ce_file_best[fpath] = val
                all_fpaths = list(dict.fromkeys([*ce_file_best.keys(), *base_file_score.keys()]))
                if all_fpaths:
                    b_min = min(base_file_score.values()) if base_file_score else -5.0
                    c_min = min(ce_file_best.values()) if ce_file_best else -5.0
                    b_vals = np.array(
                        [base_file_score.get(p, b_min - 0.5) for p in all_fpaths], dtype=np.float64
                    )
                    c_vals = np.array(
                        [ce_file_best.get(p, c_min - 0.5) for p in all_fpaths], dtype=np.float64
                    )
                    b_std = float(b_vals.std()) or 1.0
                    c_std = float(c_vals.std()) or 1.0
                    comb = 0.50 * ((b_vals - b_vals.mean()) / b_std) + 0.50 * (
                        (c_vals - c_vals.mean()) / c_std
                    )
                    ranked_f = sorted(
                        zip(all_fpaths, comb.tolist(), strict=True), key=lambda kv: -kv[1]
                    )[:top_k_results]
                    for fpath, fsc in ranked_f:
                        file_hits.append(
                            FileHit(
                                path=fpath,
                                score=float(fsc),
                                functions=tuple(funcs_by_file.get(fpath, [])[:4]),
                            )
                        )
            else:
                forder = np.argsort(-fscores, kind="stable")[:top_k_results]
                for fp in forder:
                    fpath = view.files[int(frows[fp])]
                    file_hits.append(
                        FileHit(
                            path=fpath,
                            score=float(fscores[fp]),
                            functions=tuple(funcs_by_file.get(fpath, [])[:4]),
                        )
                    )
        else:
            seen_files: dict[str, list[str]] = {}
            file_scores: dict[str, float] = {}
            for h in hits:
                seen_files.setdefault(h.path, []).append(h.qualname)
                file_scores[h.path] = max(file_scores.get(h.path, -1e9), h.score)
            for fpath, fscore in sorted(file_scores.items(), key=lambda kv: -kv[1])[:top_k_results]:
                file_hits.append(
                    FileHit(path=fpath, score=fscore, functions=tuple(seen_files[fpath][:4]))
                )

        conf_prob: float | None = None
        raw_conf_prob: float | None = None
        if (
            self._confidence is not None
            and use_semantic_stage
            and len(scores)
            and len(query.strip()) >= MIN_CHARS
        ):
            cfeat = confidence_features(scores, X[:, : len(FEATURES)], len(query))
            raw_conf_prob = float(predict_confidence(self._confidence, cfeat)[0])
            conf_prob = raw_conf_prob
        band = _confidence_band(conf_prob, self._confidence)

        margin = float(scores[order[0]] - scores[order[1]]) if len(order) >= 2 else 0.0
        agreement: float | None = None
        if sem is not None and len(view.units):
            lex_top = {int(i) for i in top_k(lex, 10) if lex[i] > 0}
            sem_top = {int(i) for i in top_k(sem, 10)}
            union = lex_top | sem_top
            agreement = len(lex_top & sem_top) / len(union) if union else 0.0

        code_idents = {n for n in mentions.code_idents if len(n) > 2} | mentions.frame_names
        resolved = sum(1 for n in code_idents if view.names.get(n, 0) > 0)
        mention_cov = (resolved / len(code_idents)) if code_idents else None
        dispersion = len({h.path for h in hits[:10]})
        top_tiers = [universal.language_tier(h.path) for h in hits[:5]]
        calibrated = not top_tiers or (sum(1 for t in top_tiers if t == 1) * 2 >= len(top_tiers))
        tier2_majority = (
            not calibrated
            and bool(top_tiers)
            and sum(1 for t in top_tiers if t == 2) * 2 >= len(top_tiers)
        )
        if conf_prob is not None and tier2_majority:
            conf_prob = _apply_tier2_platt(conf_prob)
            band = _confidence_band(conf_prob, self._confidence)
        guidance = _build_guidance(band, conf_prob, agreement, mention_cov, dispersion)
        if not calibrated and band != "too_short":
            if tier2_majority:
                guidance += (
                    " Note: confidence was Platt-adjusted using our 75-bug Tier-2 calibration pilot "
                    "(C++/C#/Ruby/PHP/Kotlin); treat it as a rough guide."
                )
            else:
                guidance += (
                    " Note: top results are in Tier-3 languages outside the calibration set; "
                    "treat the confidence percentage as a rough lead."
                )

        diag = Diagnostics(
            confidence=conf_prob,
            confidence_band=band,
            top1_top2_margin=margin,
            lexical_semantic_agreement=agreement,
            mention_coverage=mention_cov,
            mentioned_symbols=len(code_idents),
            resolved_mentions=resolved,
            file_dispersion=dispersion,
            pool_size=len(rows),
            guidance=guidance,
            confidence_calibrated=calibrated,
            raw_confidence=raw_conf_prob,
        )
        hypotheses: tuple[dict[str, str], ...] = ()
        recommended_count: int | None = None
        if listwise and len(hits) >= 2:
            from allfather.rank.listwise import rerank_listwise

            lw_input = [
                {
                    "id": h.id,
                    "path": h.path,
                    "start_line": h.start_line,
                    "end_line": h.end_line,
                    "callers": list(h.callers),
                    "callees": list(h.callees),
                    "text": view.units[view.id_to_row[h.id]].text if h.id in view.id_to_row else "",
                }
                for h in hits[:10]
            ]
            lw = rerank_listwise(query, lw_input)
            if lw is not None:
                by_id = {h.id: h for h in hits}
                reordered = [by_id[uid] for uid in lw.ordered_ids if uid in by_id]
                reordered.extend(h for h in hits if h.id not in set(lw.ordered_ids))
                hits = reordered
                hypotheses = lw.hypotheses
                recommended_count = lw.recommended_count
                stage_name = "listwise"
                # Propagate listwise hit order into file_hits so file-level results stay aligned.
                lw_funcs_by_file: dict[str, list[str]] = {}
                lw_file_order: list[str] = []
                for h in hits:
                    if h.path not in lw_funcs_by_file:
                        lw_file_order.append(h.path)
                        lw_funcs_by_file[h.path] = []
                    if h.qualname not in lw_funcs_by_file[h.path]:
                        lw_funcs_by_file[h.path].append(h.qualname)
                prior_by_path = {fh.path: fh for fh in file_hits}
                new_file_hits: list[FileHit] = []
                for rank_i, fpath in enumerate(lw_file_order):
                    prior = prior_by_path.get(fpath)
                    funcs = lw_funcs_by_file[fpath][:4]
                    if prior is not None:
                        for fn in prior.functions:
                            if fn not in funcs and len(funcs) < 4:
                                funcs.append(fn)
                    new_file_hits.append(
                        FileHit(
                            path=fpath,
                            score=float(-math.log1p(rank_i + 1)),
                            functions=tuple(funcs),
                        )
                    )
                lw_path_set = set(lw_file_order)
                for fh in file_hits:
                    if fh.path not in lw_path_set:
                        new_file_hits.append(fh)
                file_hits = new_file_hits[:top_k_results]

        all_repo_paths = self._cached_repo_files(self._languages(), scope)
        top_paths = list(dict.fromkeys(h.path for h in hits[:3]))
        co_map: dict[str, dict[str, Any]] = {}
        git_intel = self._git()
        existing_set = set(all_repo_paths)
        for src in top_paths:
            for partner in git_intel.co_changes(
                src, limit=5, include_tests=False, existing_paths=existing_set
            ):
                if partner.path in top_paths:
                    continue
                prev = co_map.get(partner.path)
                if prev is None or partner.score > prev["score"]:
                    co_map[partner.path] = {**partner.to_dict(), "with": src}
        co_changes = tuple(sorted(co_map.values(), key=lambda x: (-x["score"], x["path"]))[:6])
        related_tests = tuple(git_intel.related_tests(top_paths, all_repo_paths, limit=6))
        similar_commits = tuple(git_intel.similar_commits(query, limit=4))

        return LocateResult(
            root=str(self.root),
            stage=stage_name,
            query_chars=len(query),
            files_indexed=len(view.files),
            units_indexed=len(view.units),
            index_ms=index_ms,
            query_ms=(time.perf_counter() - t0) * 1000.0,
            hits=tuple(hits),
            files=tuple(file_hits),
            diagnostics=diag,
            co_changes=co_changes,
            related_tests=related_tests,
            similar_commits=similar_commits,
            hypotheses=hypotheses,
            recommended_count=recommended_count,
        )

    def build_context_pack(
        self,
        query: str,
        *,
        max_tokens: int = 4000,
        include_tests: bool = False,
        scope: str | None = None,
        top_k_results: int = 8,
        listwise: bool = False,
    ) -> dict[str, Any]:
        """Build a surgical, token-budgeted context bundle for coding agents (one MCP call)."""
        view, _ = self.sync(include_tests=include_tests, scope=scope)
        res = self.locate(
            query,
            top_k_results=top_k_results,
            include_tests=include_tests,
            scope=scope,
            include_text=True,
            listwise=listwise,
        )
        max_chars = max(1200, max_tokens * 4)
        top_ids = {h.id for h in res.hits[:5]}
        neighbor_sigs: list[str] = []
        seen_neighbors: set[str] = set()
        for h in res.hits[:3]:
            for nid in (*h.callers[:3], *h.callees[:3]):
                if nid in top_ids or nid in seen_neighbors:
                    continue
                seen_neighbors.add(nid)
                row = view.id_to_row.get(nid)
                if row is None:
                    continue
                u = view.units[row]
                sig_line = next(
                    (ln.strip() for ln in u.text.splitlines() if ln.strip()), u.qualname
                )
                neighbor_sigs.append(f"- `{u.path}:{u.start_line}` — `{sig_line[:140]}`")
                if len(neighbor_sigs) >= 10:
                    break
            if len(neighbor_sigs) >= 10:
                break

        md = format_context_pack(
            res,
            query,
            max_functions=res.recommended_count or min(6, top_k_results),
            max_chars=max_chars,
            neighbor_signatures=neighbor_sigs,
        )
        est_tokens = max(1, (len(md) + 3) // 4)
        return {
            "root": res.root,
            "stage": res.stage,
            "budget_tokens": max_tokens,
            "estimated_tokens": est_tokens,
            "included_symbols": [h.id for h in res.hits[: res.recommended_count or 6]],
            "diagnostics": res.diagnostics.to_dict(),
            "similar_commits": list(res.similar_commits),
            "co_changes": list(res.co_changes),
            "related_tests": list(res.related_tests),
            "markdown": md,
        }

    def inspect_symbol(
        self,
        symbol_id: str,
        *,
        include_tests: bool = True,
        context_lines: int = 0,
    ) -> dict[str, Any] | None:
        view, _ = self.sync(include_tests=include_tests)
        match_idx = view.id_to_row.get(symbol_id, -1)
        if match_idx < 0:
            matches = [i for i, u in enumerate(view.units) if u.qualname == symbol_id]
            if len(matches) == 1:
                match_idx = matches[0]
            else:
                return None
        unit = view.units[match_idx]
        source = unit.text
        start = unit.start_line
        end = unit.end_line
        if context_lines > 0:
            try:
                raw_lines = (
                    (self.root / unit.path)
                    .read_text(encoding="utf-8", errors="replace")
                    .splitlines()
                )
                start = max(1, unit.start_line - context_lines)
                end = min(len(raw_lines), unit.end_line + context_lines)
                source = "\n".join(raw_lines[start - 1 : end])
            except OSError:
                pass
        graph = view.graph
        graph_t = view.graph_csc
        return {
            "id": unit.id,
            "path": unit.path,
            "qualname": unit.qualname,
            "kind": unit.kind,
            "start_line": start,
            "end_line": end,
            "callers": [view.ids[int(c)] for c in graph_t.getcol(match_idx).indices[:16]],
            "callees": [view.ids[int(c)] for c in graph.getrow(match_idx).indices[:16]],
            "text": source,
        }

    def call_neighbors(
        self, symbol_id: str, *, include_tests: bool = False, depth: int = 1
    ) -> dict[str, Any] | None:
        view, _ = self.sync(include_tests=include_tests)
        idx = view.id_to_row.get(symbol_id)
        if idx is None:
            return None
        depth = max(1, min(depth, 3))
        graph = view.graph
        graph_t = view.graph_csc
        callers: set[int] = set()
        callees: set[int] = set()
        frontier_up = {idx}
        frontier_down = {idx}
        for _ in range(depth):
            next_up: set[int] = set()
            for node in frontier_up:
                for c in graph_t.getcol(node).indices:
                    ci = int(c)
                    if ci != idx and ci not in callers:
                        callers.add(ci)
                        next_up.add(ci)
            frontier_up = next_up
            next_down: set[int] = set()
            for node in frontier_down:
                for c in graph.getrow(node).indices:
                    ci = int(c)
                    if ci != idx and ci not in callees:
                        callees.add(ci)
                        next_down.add(ci)
            frontier_down = next_down
        return {
            "id": view.ids[idx],
            "depth": depth,
            "callers": [
                {
                    "id": view.units[i].id,
                    "path": view.units[i].path,
                    "start_line": view.units[i].start_line,
                    "end_line": view.units[i].end_line,
                }
                for i in sorted(callers)[:25]
            ],
            "callees": [
                {
                    "id": view.units[i].id,
                    "path": view.units[i].path,
                    "start_line": view.units[i].start_line,
                    "end_line": view.units[i].end_line,
                }
                for i in sorted(callees)[:25]
            ],
        }

    def find_references(
        self,
        symbol: str,
        *,
        scope: str | None = None,
        include_tests: bool = True,
        limit: int = 50,
    ) -> dict[str, Any]:
        """AST-accurate cross-repository symbol references across all 6 languages (skips comments/strings)."""
        t0 = time.perf_counter()
        view, index_ms = self.sync(include_tests=include_tests, scope=scope)
        target_path: str | None = None
        target_name = symbol.strip()
        if "::" in target_name:
            target_path, qual = target_name.split("::", 1)
            target_name = qual.rsplit(".", 1)[-1]
        elif "." in target_name:
            target_name = target_name.rsplit(".", 1)[-1]
        if not target_name:
            return {"symbol": symbol, "total": 0, "references": [], "query_ms": 0.0}

        units_by_file: dict[str, list[LocalUnit]] = defaultdict(list)
        for u in view.units:
            units_by_file[u.path].append(u)

        # Count all hits, but only read source files and find enclosing units for
        # the requested page. nsmallest keeps input order for tied references.
        total = 0
        kind_rank = {"definition": 0, "call": 1, "reference": 2}

        def candidates() -> Iterator[tuple[str, int, str]]:
            nonlocal total
            for rel, refs in view.refs_by_file.items():
                definitions = {
                    u.start_line
                    for u in units_by_file.get(rel, [])
                    if u.qualname.rsplit(".", 1)[-1] == target_name
                }
                for name, line, kind in refs:
                    if name == target_name:
                        total += 1
                        yield rel, line, "definition" if line in definitions else kind

        selected = heapq.nsmallest(
            max(1, limit),
            candidates(),
            key=lambda m: (m[0] != target_path, kind_rank.get(m[2], 3), m[0], m[1]),
        )
        file_lines_cache: dict[str, list[str]] = {}

        def _line_text(rel: str, ln: int) -> str:
            lines = file_lines_cache.get(rel)
            if lines is None:
                try:
                    lines = (
                        (self.root / rel).read_text(encoding="utf-8", errors="replace").splitlines()
                    )
                except OSError:
                    lines = []
                file_lines_cache[rel] = lines
            return lines[ln - 1].strip()[:180] if 1 <= ln <= len(lines) else ""

        trimmed = []
        for rel, line, kind in selected:
            enclosing = min(
                (u for u in units_by_file.get(rel, []) if u.start_line <= line <= u.end_line),
                key=lambda u: u.end_line - u.start_line,
                default=None,
            )
            trimmed.append(
                {
                    "path": rel,
                    "line": line,
                    "kind": kind,
                    "enclosing": enclosing.id if enclosing else f"{rel}::<module>",
                    "snippet": _line_text(rel, line),
                }
            )
        return {
            "symbol": symbol,
            "target_name": target_name,
            "total": total,
            "truncated": total > len(trimmed),
            "index_ms": round(index_ms, 1),
            "query_ms": round((time.perf_counter() - t0) * 1000.0, 2),
            "references": trimmed,
        }

    def search_code(
        self,
        query: str,
        *,
        top_k_results: int = 20,
        scope: str | None = None,
        regex: bool = False,
        case_sensitive: bool = False,
        include_modules: bool = True,
    ) -> dict[str, Any]:
        """Dual-mode structured code search: supports filters (`lang:`, `path:`, `-path:`,
        `file:`, `kind:`, `sym:`, `calls:`, `calledby:`, `imports:`, `tests:`), `/regex/`,
        module-level units, and hybrid BM25 + static-embedding ranking on free text."""
        t0 = time.perf_counter()
        parsed = parse_search_query(query, default_regex=regex, case_sensitive=case_sensitive)
        include_tests = parsed.tests in ("yes", "only")
        view, index_ms = self.sync(include_tests=include_tests, scope=scope)

        all_units = view.units
        if include_modules and view.module_units:
            all_units = view.units + view.module_units

        callers_by_name: dict[str, set[str]] = {name: set() for name in parsed.calls}
        callees_by_name: dict[str, set[str]] = {name: set() for name in parsed.calledby}
        if callers_by_name or callees_by_name:
            # The snapshot already has both graph directions. Visit only the
            # requested symbols' edges, including every definition of a name.
            for idx, u in enumerate(view.units):
                short = u.qualname.rsplit(".", 1)[-1].lower()
                if short in callers_by_name:
                    g = view.graph_csc
                    rows = g.indices[g.indptr[idx] : g.indptr[idx + 1]]
                    callers_by_name[short].update(view.units[i].id for i in rows)
                if short in callees_by_name:
                    graph = view.graph
                    cols = graph.indices[graph.indptr[idx] : graph.indptr[idx + 1]]
                    callees_by_name[short].update(view.units[i].id for i in cols)

        # A test-only checkout can fall back to the full snapshot. Keep the
        # explicit filter, but classify nearby functions in the same file once.
        is_test = lru_cache(maxsize=256)(universal.is_universal_test_path)

        def _matches_filters(u: LocalUnit) -> bool:
            if parsed.kinds and u.kind not in parsed.kinds:
                return False
            for name, callers in callers_by_name.items():
                if u.id not in callers and not any(c.lower() == name for c in u.calls):
                    return False
            for callees in callees_by_name.values():
                if u.id not in callees:
                    return False
            if parsed.tests == "only" and not is_test(u.path):
                return False
            if parsed.tests == "no" and is_test(u.path):
                return False
            if parsed.langs:
                lang = universal.detect_language(u.path, allow_tier3=True) or ""
                if lang not in parsed.langs:
                    return False
            p_low = u.path.lower()
            for inc in parsed.paths:
                if inc not in p_low:
                    return False
            for exc in parsed.exclude_paths:
                if exc in p_low:
                    return False
            for fpat in parsed.files:
                fname = u.path.rsplit("/", 1)[-1].lower()
                if not (fnmatch.fnmatch(fname, fpat) or fpat in fname):
                    return False
            for spat in parsed.syms:
                q_low = u.qualname.lower()
                short = q_low.rsplit(".", 1)[-1]
                if not (
                    fnmatch.fnmatch(q_low, spat) or fnmatch.fnmatch(short, spat) or spat in q_low
                ):
                    return False
            for imp in parsed.imports:
                raw_imps = view.raw_imports_by_file.get(u.path, ())
                res_imps = view.imports_by_file.get(u.path, ())
                if not any(imp in x.lower() for x in (*raw_imps, *res_imps)):
                    return False
            return True

        pattern: re.Pattern[str] | None = None
        trigram_prefiltered = False
        candidates: Iterator[LocalUnit] = iter(all_units)
        if parsed.regex_pattern:
            flags = 0 if parsed.case_sensitive else re.IGNORECASE
            try:
                pattern = re.compile(parsed.regex_pattern, flags)
            except re.error as err:
                return {
                    "query": query,
                    "error": f"invalid regex: {err}",
                    "filters": parsed.to_dict(),
                    "hits": [],
                }
            if len(all_units) >= 64:
                with self._state_lock:
                    t_idx = view.trigram_all if include_modules else view.trigram_units
                if t_idx is None:
                    built = TrigramIndex([u.text for u in all_units])
                    with self._state_lock:
                        if include_modules:
                            if view.trigram_all is None:
                                view.trigram_all = built
                            t_idx = view.trigram_all
                        else:
                            if view.trigram_units is None:
                                view.trigram_units = built
                            t_idx = view.trigram_units
                cand_ids = t_idx.candidates_for_regex(parsed.regex_pattern)
                if cand_ids is not None:
                    trigram_prefiltered = True
                    candidates = (all_units[i] for i in sorted(cand_ids))
        filtered = filter(_matches_filters, candidates)

        lex_scores: np.ndarray | None = None
        sem_scores: np.ndarray | None = None
        free = parsed.free_text.strip()
        if free and len(view.units):
            with self._sync_lock:
                free_vec = self._vocab.lookup(code_counts(free))
            lex_scores = view.index.scores(free_vec)
            if self._static is not None and view.embeddings is not None:
                qv = self._static.encode([free])[0]
                sem_scores = (view.embeddings @ qv).astype(np.float32)

        free_tokens = list(code_counts(free).keys()) if free else []
        lex_max = float(lex_scores.max()) if lex_scores is not None and len(lex_scores) else 0.0
        total_matched = 0

        def scored() -> Iterator[tuple[float, LocalUnit, list[dict[str, Any]]]]:
            nonlocal total_matched
            for u in filtered:
                line_hits: list[dict[str, Any]] = []
                if pattern is not None:
                    for offset, ln in enumerate(u.text.splitlines()):
                        if pattern.search(ln):
                            line_hits.append(
                                {"line": u.start_line + offset, "text": ln.strip()[:180]}
                            )
                            if len(line_hits) >= 4:
                                break
                    if not line_hits:
                        continue

                score = 0.0
                row = view.id_to_row.get(u.id)
                if row is not None:
                    if lex_scores is not None and lex_max > 0:
                        score += 2.0 * (float(lex_scores[row]) / lex_max)
                    if sem_scores is not None:
                        score += max(0.0, float(sem_scores[row]))
                elif free_tokens:
                    u_counts = code_counts(f"{u.path}\n{u.text}")
                    overlap = sum(1 for t in free_tokens if u_counts.get(t, 0) > 0)
                    if overlap == 0 and pattern is None:
                        continue
                    score += overlap / max(1, len(free_tokens))

                if pattern is not None:
                    score += 1.5 + 0.1 * len(line_hits)
                if free and score <= 0 and pattern is None:
                    continue
                total_matched += 1
                yield score, u, line_hits

        top_items = heapq.nsmallest(
            max(1, top_k_results),
            scored(),
            key=lambda item: (-item[0], item[1].path, item[1].start_line),
        )
        results = [
            {
                "id": u.id,
                "path": u.path,
                "qualname": u.qualname,
                "kind": u.kind,
                "language": universal.detect_language(u.path, allow_tier3=True) or "unknown",
                "start_line": u.start_line,
                "end_line": u.end_line,
                "score": round(sc, 4),
                "matches": lhits,
                "preview": "\n".join(u.text.splitlines()[:6])[:400],
            }
            for sc, u, lhits in top_items
        ]
        return {
            "query": query,
            "filters": parsed.to_dict(),
            "total_matched": total_matched,
            "trigram_prefiltered": trigram_prefiltered,
            "index_ms": round(index_ms, 1),
            "query_ms": round((time.perf_counter() - t0) * 1000.0, 2),
            "hits": results,
        }

    def co_change_neighbors(
        self,
        target: str,
        *,
        limit: int = 8,
        include_tests: bool = True,
    ) -> dict[str, Any]:
        """Git temporal co-change partners, companion tests, AST import neighbors, and churn."""
        t0 = time.perf_counter()
        view, index_ms = self.sync(include_tests=True)
        symbol_id: str | None = None
        if "::" in target:
            path, _ = target.split("::", 1)
            symbol_id = target
        else:
            path = target.replace("\\", "/")

        all_paths = self._cached_repo_files(self._languages(), None)
        existing = set(all_paths)
        git_intel = self._git()
        partners = [
            p.to_dict()
            for p in git_intel.co_changes(
                path, limit=limit, include_tests=include_tests, existing_paths=existing
            )
        ]
        tests = git_intel.related_tests([path], all_paths, limit=limit)
        summary = git_intel.file_summary(path)
        imports = list(view.imports_by_file.get(path, ()))[:16]
        imported_by = list(view.imported_by_file.get(path, ()))[:16]
        out: dict[str, Any] = {
            "target": target,
            "path": path,
            "index_ms": round(index_ms, 1),
            "query_ms": round((time.perf_counter() - t0) * 1000.0, 2),
            "co_changes": partners,
            "related_tests": tests,
            "imports": imports,
            "imported_by": imported_by,
            **summary,
        }
        if symbol_id is not None:
            cal = self.call_neighbors(symbol_id, include_tests=include_tests, depth=1)
            if cal is not None:
                out["callers"] = cal["callers"]
                out["callees"] = cal["callees"]
        return out

    def diff_impact(
        self,
        ref: str | None = None,
        *,
        depth: int = 2,
        limit: int = 15,
    ) -> dict[str, Any]:
        """Map git diff changes to exact modified Tree-sitter symbols, reverse call/import
        blast radius, likely forgotten co-changed files, and recommended tests to run."""
        t0 = time.perf_counter()
        view, index_ms = self.sync(include_tests=True, force_refresh=True)
        git_intel = self._git()
        changed = git_intel.working_diff(ref=ref)
        changed_paths = [c.path for c in changed]
        changed_set = set(changed_paths)

        units_by_file: dict[str, list[LocalUnit]] = defaultdict(list)
        for u in view.units:
            units_by_file[u.path].append(u)

        modified_symbols: list[dict[str, Any]] = []
        mod_symbol_ids: list[str] = []
        for cf in changed:
            touched = set(cf.touched_lines)
            matched_here = False
            for u in units_by_file.get(cf.path, []):
                if any(u.start_line <= ln <= u.end_line for ln in touched):
                    matched_here = True
                    mod_symbol_ids.append(u.id)
                    modified_symbols.append(
                        {
                            "id": u.id,
                            "path": u.path,
                            "qualname": u.qualname,
                            "kind": u.kind,
                            "start_line": u.start_line,
                            "end_line": u.end_line,
                        }
                    )
            if not matched_here and cf.status != "removed":
                modified_symbols.append(
                    {
                        "id": f"{cf.path}::<module>",
                        "path": cf.path,
                        "qualname": "<module>",
                        "kind": MODULE,
                        "start_line": min(touched) if touched else 1,
                        "end_line": max(touched) if touched else 1,
                    }
                )

        # Reverse call-graph traversal from modified symbols
        impacted_callers: dict[str, dict[str, Any]] = {}
        mod_set = set(mod_symbol_ids)
        for sid in mod_symbol_ids:
            cal = self.call_neighbors(sid, include_tests=True, depth=depth)
            if cal is None:
                continue
            for caller in cal["callers"]:
                cid = caller["id"]
                if cid in mod_set:
                    continue
                entry = impacted_callers.setdefault(cid, {**caller, "calls_modified": []})
                if sid not in entry["calls_modified"]:
                    entry["calls_modified"].append(sid)

        # Reverse import graph
        impacted_importers: dict[str, list[str]] = defaultdict(list)
        for p in changed_paths:
            for importer in view.imported_by_file.get(p, ()):
                if importer not in changed_set:
                    impacted_importers[importer].append(p)

        # Likely forgotten co-change files (not in diff yet!)
        all_paths = self._cached_repo_files(self._languages(), None)
        existing = set(all_paths)
        forgotten: dict[str, dict[str, Any]] = {}
        for p in changed_paths:
            for partner in git_intel.co_changes(
                p, limit=8, include_tests=False, existing_paths=existing
            ):
                if partner.path in changed_set:
                    continue
                prev = forgotten.get(partner.path)
                if prev is None or partner.score > prev["score"]:
                    forgotten[partner.path] = {**partner.to_dict(), "co_changed_with": p}

        # Recommended tests (co-change + naming + test callers of modified symbols)
        rec_tests = git_intel.related_tests(changed_paths, all_paths, limit=limit)
        rec_map = {t["path"]: t for t in rec_tests}
        for caller in impacted_callers.values():
            cp = caller["path"]
            if universal.is_universal_test_path(cp):
                reason = f"calls {caller['calls_modified'][0]}"
                if cp in rec_map:
                    rec_map[cp]["score"] = round(rec_map[cp]["score"] + 2.5, 3)
                    if reason not in rec_map[cp]["reasons"]:
                        rec_map[cp]["reasons"].append(reason)
                else:
                    rec_map[cp] = {
                        "path": cp,
                        "score": 2.5,
                        "reasons": [reason],
                    }
        for imp_path in impacted_importers:
            if universal.is_universal_test_path(imp_path):
                reason = f"imports {impacted_importers[imp_path][0]}"
                if imp_path in rec_map:
                    rec_map[imp_path]["score"] = round(rec_map[imp_path]["score"] + 1.5, 3)
                    if reason not in rec_map[imp_path]["reasons"]:
                        rec_map[imp_path]["reasons"].append(reason)
                else:
                    rec_map[imp_path] = {
                        "path": imp_path,
                        "score": 1.5,
                        "reasons": [reason],
                    }
        recommended_tests = sorted(rec_map.values(), key=lambda x: (-x["score"], x["path"]))[:limit]

        return {
            "ref": ref or "working-tree",
            "index_ms": round(index_ms, 1),
            "query_ms": round((time.perf_counter() - t0) * 1000.0, 2),
            "changed_files": [
                {
                    "path": c.path,
                    "status": c.status,
                    "lines_added": len(c.added_lines),
                    "lines_removed": len(c.removed_lines),
                }
                for c in changed
            ],
            "modified_symbols": modified_symbols[:limit],
            "impacted_callers": sorted(
                impacted_callers.values(),
                key=lambda x: (-len(x["calls_modified"]), x["path"], x["start_line"]),
            )[:limit],
            "impacted_importers": [
                {"path": p, "imports_modified": sorted(srcs)}
                for p, srcs in sorted(
                    impacted_importers.items(), key=lambda kv: (-len(kv[1]), kv[0])
                )[:limit]
            ],
            "likely_forgotten_co_changes": sorted(
                forgotten.values(), key=lambda x: (-x["score"], x["path"])
            )[:limit],
            "recommended_tests": recommended_tests,
        }


_LANG_ALIASES = {
    "py": multi.PYTHON,
    "python": multi.PYTHON,
    "js": multi.JAVASCRIPT,
    "javascript": multi.JAVASCRIPT,
    "jsx": multi.JAVASCRIPT,
    "ts": multi.TYPESCRIPT,
    "typescript": multi.TYPESCRIPT,
    "tsx": multi.TSX,
    "go": multi.GO,
    "golang": multi.GO,
    "java": multi.JAVA,
    "rs": multi.RUST,
    "rust": multi.RUST,
    "c": "c",
    "cpp": "cpp",
    "c++": "cpp",
    "cxx": "cpp",
    "cs": "csharp",
    "csharp": "csharp",
    "c#": "csharp",
    "kt": "kotlin",
    "kotlin": "kotlin",
    "swift": "swift",
    "rb": "ruby",
    "ruby": "ruby",
    "php": "php",
    "scala": "scala",
    "dart": "dart",
    "ex": "elixir",
    "elixir": "elixir",
    "zig": "zig",
    "sh": "shell",
    "bash": "shell",
    "zsh": "shell",
    "shell": "shell",
    "lua": "lua",
    "r": "r",
    "pl": "perl",
    "perl": "perl",
    "hs": "haskell",
    "haskell": "haskell",
    "ml": "ocaml",
    "ocaml": "ocaml",
    "sol": "solidity",
    "solidity": "solidity",
    "sql": "sql",
    "tf": "hcl",
    "terraform": "hcl",
    "hcl": "hcl",
    "vue": "vue",
    "svelte": "svelte",
    "astro": "astro",
    "objc": "objc",
    "groovy": "groovy",
    "jl": "julia",
    "julia": "julia",
    "erl": "erlang",
    "erlang": "erlang",
    "clj": "clojure",
    "clojure": "clojure",
    "fs": "fsharp",
    "fsharp": "fsharp",
    "nim": "nim",
    "v": "vlang",
    "fortran": "fortran",
    "sv": "verilog",
    "verilog": "verilog",
    "proto": "proto",
    "graphql": "graphql",
    "gql": "graphql",
    "cr": "crystal",
    "crystal": "crystal",
    "gleam": "gleam",
    "odin": "odin",
    "mojo": "mojo",
    "move": "move",
    "cairo": "cairo",
    "nix": "nix",
    "cmake": "cmake",
    "make": "makefile",
    "makefile": "makefile",
    "docker": "dockerfile",
    "dockerfile": "dockerfile",
}


@dataclass(frozen=True, slots=True)
class ParsedQuery:
    free_text: str
    langs: tuple[str, ...] = ()
    paths: tuple[str, ...] = ()
    exclude_paths: tuple[str, ...] = ()
    files: tuple[str, ...] = ()
    kinds: tuple[str, ...] = ()
    syms: tuple[str, ...] = ()
    calls: tuple[str, ...] = ()
    calledby: tuple[str, ...] = ()
    imports: tuple[str, ...] = ()
    tests: str = "no"
    regex_pattern: str | None = None
    case_sensitive: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "free_text": self.free_text,
            "langs": list(self.langs),
            "paths": list(self.paths),
            "exclude_paths": list(self.exclude_paths),
            "files": list(self.files),
            "kinds": list(self.kinds),
            "syms": list(self.syms),
            "calls": list(self.calls),
            "calledby": list(self.calledby),
            "imports": list(self.imports),
            "tests": self.tests,
            "regex_pattern": self.regex_pattern,
            "case_sensitive": self.case_sensitive,
        }


def parse_search_query(
    raw: str, *, default_regex: bool = False, case_sensitive: bool = False
) -> ParsedQuery:
    """Parse structured code-search filters (`lang:`, `path:`, `-path:`, `file:`, `kind:`,
    `sym:`, `calls:`, `calledby:`, `imports:`, `tests:`, `/regex/`) from a query string."""
    if default_regex:
        return ParsedQuery(free_text="", regex_pattern=raw, case_sensitive=case_sensitive)
    # Extract /regex/i? tokens before shlex.split so regex backslashes (\s, \(, \d) are preserved verbatim.
    regex_pat: str | None = None
    cs = case_sensitive

    def _extract_slash_regex(match: re.Match[str]) -> str:
        nonlocal regex_pat, cs
        tok = match.group(0)
        if tok.endswith("/i"):
            regex_pat = tok[1:-2]
            cs = False
        else:
            regex_pat = tok[1:-1]
        return " "

    cleaned_raw = re.sub(r"(?<!\S)/(?:\\.|[^/\s])+/i?(?!\S)", _extract_slash_regex, raw)
    try:
        tokens = shlex.split(cleaned_raw)
    except ValueError:
        tokens = cleaned_raw.split()
    langs: list[str] = []
    paths: list[str] = []
    exclude_paths: list[str] = []
    files: list[str] = []
    kinds: list[str] = []
    syms: list[str] = []
    calls: list[str] = []
    calledby: list[str] = []
    imports: list[str] = []
    free: list[str] = []
    tests = "no"

    for tok in tokens:
        if len(tok) >= 3 and tok.startswith("/") and tok.endswith(("/", "/i")):
            if tok.endswith("/i"):
                regex_pat = tok[1:-2]
                cs = False
            else:
                regex_pat = tok[1:-1]
            continue
        if ":" in tok and not tok.startswith(":") and "::" not in tok:
            key, val = tok.split(":", 1)
            k = key.lower()
            v = val.strip()
            if not v:
                free.append(tok)
                continue
            if k in ("lang", "language"):
                for item in v.lower().split(","):
                    raw_item = item.strip()
                    mapped = _LANG_ALIASES.get(raw_item, raw_item if raw_item else None)
                    if mapped:
                        langs.append(mapped)
                        if mapped == multi.TYPESCRIPT and "tsx" not in v.lower():
                            langs.append(multi.TSX)
                continue
            if k == "path":
                paths.append(v.lower().replace("\\", "/"))
                continue
            if k in ("-path", "!path"):
                exclude_paths.append(v.lower().replace("\\", "/"))
                continue
            if k == "file":
                files.append(v.lower())
                continue
            if k == "kind":
                kinds.extend(x.strip().lower() for x in v.split(",") if x.strip())
                continue
            if k in ("sym", "symbol"):
                syms.append(v.lower())
                continue
            if k == "calls":
                calls.append(v.lower())
                continue
            if k in ("calledby", "caller"):
                calledby.append(v.lower())
                continue
            if k in ("imports", "import"):
                imports.append(v.lower())
                continue
            if k in ("tests", "in"):
                lv = v.lower()
                if lv in ("yes", "true", "all", "1"):
                    tests = "yes"
                elif lv in ("only", "tests"):
                    tests = "only"
                elif lv in ("no", "false", "0"):
                    tests = "no"
                continue
        free.append(tok)

    return ParsedQuery(
        free_text=" ".join(free),
        langs=tuple(dict.fromkeys(langs)),
        paths=tuple(paths),
        exclude_paths=tuple(exclude_paths),
        files=tuple(files),
        kinds=tuple(dict.fromkeys(kinds)),
        syms=tuple(syms),
        calls=tuple(calls),
        calledby=tuple(calledby),
        imports=tuple(imports),
        tests=tests,
        regex_pattern=regex_pat,
        case_sensitive=cs,
    )


def format_context_pack(
    result: LocateResult,
    query: str,
    *,
    max_functions: int = 5,
    max_chars: int = 12_000,
    neighbor_signatures: list[str] | None = None,
) -> str:
    """Render a compact, evidence-grounded Markdown context pack for developers or coding agents."""
    d = result.diagnostics
    conf = (
        f"{d.confidence_band.upper()} ({round(d.confidence * 100)}% est. hit@10)"
        if d.confidence is not None
        else "UNESTIMATED (short query)"
    )
    hyp_map = {h["id"]: h["reason"] for h in result.hypotheses}
    lines = [
        "# Allfather Localization Context Pack",
        "",
        f"- **Repository:** `{result.root}` ({result.files_indexed:,} files, {result.units_indexed:,} units, stage: `{result.stage}`)",
        f"- **Confidence:** {conf}"
        + (" *(uncalibrated Tier-2/3)*" if not d.confidence_calibrated else ""),
        f"- **Guidance:** {d.guidance}",
        "",
        "## Query",
        "",
        query.strip()[:1500],
        "",
        "## Top Candidate Functions",
        "",
    ]
    used = sum(len(line) + 1 for line in lines)
    for i, hit in enumerate(result.hits[:max_functions], start=1):
        why_str = ", ".join(f"{lbl} ({val:+.2f})" for lbl, val in hit.why[:3])
        reasons_str = ", ".join(hit.reasons) if hit.reasons else "lexical/semantic match"
        header = [
            f"### {i}. `{hit.qualname}` — `{hit.path}:{hit.start_line}-{hit.end_line}`",
            f"- **Signals:** {reasons_str}" + (f" | **Why:** {why_str}" if why_str else ""),
        ]
        if hit.id in hyp_map:
            header.append(f"- **Hypothesis:** {hyp_map[hit.id]}")
        if hit.callers:
            header.append(f"- **Callers:** {', '.join(f'`{c}`' for c in hit.callers[:4])}")
        if hit.callees:
            header.append(f"- **Callees:** {', '.join(f'`{c}`' for c in hit.callees[:4])}")
        block = "\n".join(header) + "\n"
        if hit.text:
            snippet = hit.text
            budget = max_chars - used - len(block) - 32
            if budget > 120:
                if len(snippet) > budget:
                    snippet = snippet[:budget] + "\n# ... truncated ..."
                lang = universal.detect_language(hit.path, allow_tier3=True) or ""
                block += f"\n```{lang}\n{snippet}\n```\n"
        block += "\n"
        if used + len(block) > max_chars and i > 1:
            break
        lines.append(block.rstrip("\n"))
        used += len(block)
    if neighbor_signatures:
        lines.append("## 1-Hop Neighbor Signatures")
        lines.append("")
        lines.extend(neighbor_signatures[:10])
        lines.append("")
    if result.files:
        lines.append("## Top Candidate Files")
        lines.append("")
        for i, fh in enumerate(result.files[:5], start=1):
            fns = ", ".join(f"`{fn}`" for fn in fh.functions[:3])
            lines.append(f"{i}. `{fh.path}`" + (f" — {fns}" if fns else ""))
    if result.similar_commits:
        lines.append("")
        lines.append("## Similar Past Commits (Local Git History)")
        lines.append("")
        lines.extend(
            f"- `{c['sha']}` ({'fix, ' if c['is_fix'] else ''}{c['age_days']}d ago): "
            f"{c['subject']} — files: {', '.join(f'`{f}`' for f in c['files'][:3])}"
            for c in result.similar_commits[:4]
        )
    if result.co_changes:
        lines.append("")
        lines.append("## Frequently Co-Changed Files (Git History)")
        lines.append("")
        lines.extend(
            f"- `{c['path']}` (co-changed {c['shared_commits']}x with `{c['with']}`, "
            f"conf {round(c['confidence'] * 100)}%)"
            for c in result.co_changes[:4]
        )
    if result.related_tests:
        lines.append("")
        lines.append("## Related Tests to Run")
        lines.append("")
        lines.extend(
            f"- `{t['path']}` ({'; '.join(t['reasons'])})" for t in result.related_tests[:4]
        )
    return "\n".join(lines).strip() + "\n"
