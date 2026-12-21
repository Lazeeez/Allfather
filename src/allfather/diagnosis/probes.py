"""Typed, read-only, deterministic Diagnostic Probe DSL and two-stage teacher contracts.

Replaces error-prone free-form Python script synthesis (0/6 approved actions in pilots
7445063 and 7457999) with schema-validated, non-executing structural and regex probes
that run deterministically on pinned snapshots or local repositories.
"""

from __future__ import annotations

import ast
import hashlib
import json
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from allfather.diagnosis.policy import Action, State
from allfather.index.chunker import MODULE, chunk_file
from allfather.parsing import symbols as multi
from allfather.parsing import universal

PROBE_DSL_SCHEMA = "diagnostic-probe-dsl-v1"
STAGE1_SCHEMA = "diagnostic-hypotheses-v1"
STAGE2_SCHEMA = "diagnostic-probes-v1"

ALLOWED_KINDS = frozenset(
    {
        "regex_probe",
        "ast_symbol",
        "call_site",
        "branch_guard",
        "text_pattern",
    }
)
MAX_PATTERN_CHARS = 300
MAX_TEST_INPUTS = 12
MAX_INPUT_CHARS = 200
MAX_FILE_BYTES = 2_000_000
MAX_OBSERVATION_CHARS = 200


class ProbeValidationError(ValueError):
    pass


def _safe_relpath(path: str) -> str:
    if (
        not isinstance(path, str)
        or not path
        or len(path) > 500
        or path.startswith("/")
        or "\\" in path
        or "\x00" in path
    ):
        raise ProbeValidationError(f"unsafe relative path: {path!r}")
    parts = path.split("/")
    if any(p in ("", ".", "..") for p in parts):
        raise ProbeValidationError(f"unsafe path segment in: {path!r}")
    return path


def _validate_pattern(pattern: Any, label: str = "pattern") -> str:
    if not isinstance(pattern, str) or not pattern or len(pattern) > MAX_PATTERN_CHARS:
        raise ProbeValidationError(f"{label} must be a 1-{MAX_PATTERN_CHARS} char string")
    try:
        re.compile(pattern)
    except re.error as err:
        raise ProbeValidationError(f"invalid regex {label}: {err}") from err
    return pattern


@dataclass(frozen=True, slots=True)
class ProbeSpec:
    id: str
    kind: str
    path: str
    description: str
    params: dict[str, Any]
    estimated_seconds: float = 0.2

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "kind": self.kind,
            "path": self.path,
            "description": self.description,
            "params": self.params,
            "estimated_seconds": self.estimated_seconds,
        }

    def digest(self) -> str:
        raw = json.dumps(self.to_dict(), sort_keys=True, separators=(",", ":")).encode("utf-8")
        return hashlib.sha256(raw).hexdigest()


def validate_probe(raw: dict[str, Any], *, allowed_paths: set[str] | None = None) -> ProbeSpec:
    if not isinstance(raw, dict):
        raise ProbeValidationError("probe must be a JSON object")
    probe_id = raw.get("id")
    if not isinstance(probe_id, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", probe_id):
        raise ProbeValidationError(f"invalid probe id: {probe_id!r}")
    kind = raw.get("kind")
    if kind not in ALLOWED_KINDS:
        raise ProbeValidationError(f"unsupported probe kind: {kind!r}")
    path = _safe_relpath(raw.get("path", ""))
    if allowed_paths is not None and path not in allowed_paths:
        raise ProbeValidationError(f"probe path {path!r} is not in declared context paths")
    description = raw.get("description", "")
    if not isinstance(description, str) or not description.strip() or len(description) > 400:
        raise ProbeValidationError("probe requires a nonempty description (<=400 chars)")
    est = raw.get("estimated_seconds", 0.2)
    if not isinstance(est, (int, float)) or not (0 < float(est) <= 20.0):
        raise ProbeValidationError("estimated_seconds must be in (0, 20]")
    params = raw.get("params")
    if not isinstance(params, dict):
        raise ProbeValidationError("probe params must be an object")

    clean_params: dict[str, Any] = {}
    if kind == "regex_probe":
        if "source_regex" in params:
            clean_params["source_regex"] = _validate_pattern(params["source_regex"], "source_regex")
        if "pattern" in params:
            clean_params["pattern"] = _validate_pattern(params["pattern"], "pattern")
        if "source_regex" not in clean_params and "pattern" not in clean_params:
            raise ProbeValidationError("regex_probe requires 'pattern' or 'source_regex'")
        inputs = params.get("test_inputs", [])
        if (
            not isinstance(inputs, list)
            or not 1 <= len(inputs) <= MAX_TEST_INPUTS
            or any(not isinstance(s, str) or len(s) > MAX_INPUT_CHARS for s in inputs)
        ):
            raise ProbeValidationError(
                f"regex_probe requires 1-{MAX_TEST_INPUTS} string test_inputs"
            )
        clean_params["test_inputs"] = list(inputs)
        clean_params["ignore_case"] = bool(params.get("ignore_case", False))
        if "symbol" in params and params["symbol"]:
            if not isinstance(params["symbol"], str) or len(params["symbol"]) > 120:
                raise ProbeValidationError("invalid symbol filter")
            clean_params["symbol"] = params["symbol"]
    elif kind == "ast_symbol":
        symbol = params.get("symbol")
        if not isinstance(symbol, str) or not symbol.strip() or len(symbol) > 120:
            raise ProbeValidationError("ast_symbol requires a nonempty 'symbol'")
        clean_params["symbol"] = symbol.strip()
        check = params.get("check", "exists")
        if check not in {"exists", "signature", "contains_name", "contains_literal", "decorator"}:
            raise ProbeValidationError(f"unsupported ast_symbol check: {check!r}")
        clean_params["check"] = check
        if check in {"contains_name", "contains_literal", "decorator"}:
            target = params.get("target")
            if not isinstance(target, str) or not target or len(target) > 120:
                raise ProbeValidationError(f"ast_symbol check {check!r} requires nonempty 'target'")
            clean_params["target"] = target
    elif kind == "call_site":
        callee = params.get("callee")
        if not isinstance(callee, str) or not callee.strip() or len(callee) > 120:
            raise ProbeValidationError("call_site requires nonempty 'callee'")
        clean_params["callee"] = callee.strip()
        if params.get("within_symbol"):
            clean_params["within_symbol"] = str(params["within_symbol"])[:120]
        if params.get("keyword"):
            clean_params["keyword"] = str(params["keyword"])[:80]
    elif kind == "branch_guard":
        symbol = params.get("symbol")
        guard_token = params.get("guard_token")
        if not isinstance(symbol, str) or not symbol.strip():
            raise ProbeValidationError("branch_guard requires 'symbol'")
        if not isinstance(guard_token, str) or not guard_token.strip():
            raise ProbeValidationError("branch_guard requires 'guard_token'")
        clean_params["symbol"] = symbol.strip()[:120]
        clean_params["guard_token"] = guard_token.strip()[:120]
    elif kind == "text_pattern":
        clean_params["pattern"] = _validate_pattern(params.get("pattern"), "pattern")
        clean_params["ignore_case"] = bool(params.get("ignore_case", False))
        if "start_line" in params:
            sl = int(params["start_line"])
            if sl < 1:
                raise ProbeValidationError("start_line must be >= 1")
            clean_params["start_line"] = sl
        if "end_line" in params:
            el = int(params["end_line"])
            if el < clean_params.get("start_line", 1):
                raise ProbeValidationError("end_line must be >= start_line")
            clean_params["end_line"] = el

    return ProbeSpec(
        id=probe_id,
        kind=kind,
        path=path,
        description=description.strip(),
        params=clean_params,
        estimated_seconds=float(est),
    )


def _find_python_node(tree: ast.AST, symbol: str) -> ast.AST | None:
    target_parts = symbol.split(".")

    def walk(node: ast.AST, prefix: list[str]) -> ast.AST | None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                qual = [*prefix, child.name]
                if qual == target_parts or (
                    len(target_parts) == 1 and child.name == target_parts[0]
                ):
                    return child
                nested = walk(child, qual)
                if nested is not None:
                    return nested
            elif isinstance(child, (ast.Assign, ast.AnnAssign)):
                names: list[str] = []
                if isinstance(child, ast.Assign):
                    for t in child.targets:
                        if isinstance(t, ast.Name):
                            names.append(t.id)
                elif isinstance(child.target, ast.Name):
                    names.append(child.target.id)
                if any(n == target_parts[-1] for n in names) and len(target_parts) == 1:
                    return child
        return None

    return walk(tree, [])


def _extract_source_regexes(source: str, filter_regex: str, symbol: str | None) -> list[str]:
    compiled_filter = re.compile(filter_regex)
    found: list[str] = []
    try:
        tree = ast.parse(source)
        scope: ast.AST = _find_python_node(tree, symbol) or tree if symbol else tree
        for node in ast.walk(scope):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                val = node.value
                if 1 <= len(val) <= MAX_PATTERN_CHARS and compiled_filter.search(val):
                    found.append(val)
    except SyntaxError:
        for m in re.finditer(r"""(?:r)?['"]([^'"\n]{1,300})['"]""", source):
            if compiled_filter.search(m.group(1)):
                found.append(m.group(1))
    return list(dict.fromkeys(found))


def _ts_nodes_in_span(tree: Any, start_line: int, end_line: int):
    """Yield every Tree-sitter AST node whose line span falls inside [start_line, end_line]."""
    stack = [tree.root_node]
    while stack:
        node = stack.pop()
        ns = node.start_point[0] + 1
        ne = node.end_point[0] + 1
        if ne < start_line or ns > end_line:
            continue
        yield node
        if node.named_child_count:
            stack.extend(reversed(node.named_children))


_TS_BRANCH_TYPES = frozenset(
    {
        "if_statement",
        "if_expression",
        "switch_statement",
        "expression_switch_statement",
        "type_switch_statement",
        "switch_expression",
        "match_expression",
        "ternary_expression",
        "conditional_expression",
    }
)
_TS_LITERAL_TYPES = frozenset(
    {
        "string",
        "string_fragment",
        "string_literal",
        "interpreted_string_literal",
        "raw_string_literal",
        "template_string",
        "number",
        "integer_literal",
        "float_literal",
        "decimal_integer_literal",
        "int_literal",
        "true",
        "false",
        "boolean_literal",
        "null",
        "nil",
    }
)
_TS_DECORATOR_TYPES = frozenset({"decorator", "marker_annotation", "annotation", "attribute_item"})


def _ts_non_python_ast_symbol(
    raw: bytes, path: str, symbol: str, check: str, target: str | None
) -> tuple[str, dict[str, Any]]:
    lang = multi.language_of(path)
    chunks = [c for c in chunk_file(raw, path) if c.kind != MODULE]
    match = next(
        (c for c in chunks if c.qualname == symbol or c.qualname.rsplit(".", 1)[-1] == symbol),
        None,
    )
    if match is None:
        return "symbol_missing", {"symbol": symbol}
    if check == "exists":
        return f"present:{match.kind}", {
            "symbol": match.qualname,
            "start_line": match.start_line,
            "end_line": match.end_line,
        }
    if lang is None:
        u_lang = universal.detect_language(path, allow_tier3=True)
        if check == "contains_name" and target and u_lang is not None:
            refs = universal.universal_references(raw, path, u_lang)
            hits = [
                ln
                for name, ln, _ in refs
                if name == target and match.start_line <= ln <= match.end_line
            ]
            return ("found" if hits else "absent"), {
                "symbol": match.qualname,
                "target": target,
                "lines": hits[:20],
            }
        if check in {"contains_name", "contains_literal", "decorator"}:
            found = bool(target and target in match.text)
            return ("found" if found else "absent"), {"symbol": match.qualname}
        first_line = match.text.splitlines()[0].strip() if match.text else ""
        return f"head:{first_line}"[:MAX_OBSERVATION_CHARS], {"symbol": match.qualname}

    tree = multi.parse(raw, lang)
    if check == "contains_name" and target:
        refs = multi.symbol_references(tree, lang)
        hits = [
            ln
            for name, ln, _ in refs
            if name == target and match.start_line <= ln <= match.end_line
        ]
        return ("found" if hits else "absent"), {
            "symbol": match.qualname,
            "target": target,
            "lines": hits[:20],
        }
    if check == "contains_literal" and target:
        hits = []
        for n in _ts_nodes_in_span(tree, match.start_line, match.end_line):
            if n.type in _TS_LITERAL_TYPES and n.text:
                val = n.text.decode("utf-8", "replace").strip("\"'`")
                if val == target:
                    hits.append(n.start_point[0] + 1)
        return ("found" if hits else "absent"), {
            "symbol": match.qualname,
            "target": target,
            "lines": sorted(set(hits))[:20],
        }
    if check == "decorator" and target:
        decs: list[str] = []
        for n in _ts_nodes_in_span(tree, max(1, match.start_line - 5), match.end_line):
            if n.type in _TS_DECORATOR_TYPES and n.text:
                decs.append(n.text.decode("utf-8", "replace"))
        matched = [d for d in decs if target in d]
        return ("found" if matched else "absent"), {
            "symbol": match.qualname,
            "decorators": decs[:10],
        }
    first_line = match.text.splitlines()[0].strip() if match.text else ""
    return f"head:{first_line}"[:MAX_OBSERVATION_CHARS], {"symbol": match.qualname}


def _ts_non_python_call_site(
    raw: bytes, path: str, callee: str, within: str | None
) -> tuple[str, dict[str, Any]]:
    lang = multi.language_of(path)
    sl, el = 1, 10**9
    if within:
        chunks = [c for c in chunk_file(raw, path) if c.kind != MODULE]
        match = next(
            (c for c in chunks if c.qualname == within or c.qualname.rsplit(".", 1)[-1] == within),
            None,
        )
        if match is None:
            return "scope_missing", {"within_symbol": within}
        sl, el = match.start_line, match.end_line
    if lang is not None:
        tree = multi.parse(raw, lang)
        lines = [
            ln for name, ln in multi.call_sites(tree, lang) if name == callee and sl <= ln <= el
        ]
        return (f"calls:{len(lines)}" if lines else "no_calls"), {"lines": lines[:20]}
    u_lang = universal.detect_language(path, allow_tier3=True)
    if u_lang is not None:
        lines = [
            ln
            for name, ln in universal.universal_call_sites(raw, path, u_lang)
            if name == callee and sl <= ln <= el
        ]
        return (f"calls:{len(lines)}" if lines else "no_calls"), {"lines": lines[:20]}
    source = raw.decode("utf-8", "replace")
    pattern = re.compile(rf"\b{re.escape(callee)}\s*\(")
    lines = [
        i
        for i, ln in enumerate(source.splitlines(), start=1)
        if sl <= i <= el and pattern.search(ln)
    ]
    return (f"calls:{len(lines)}" if lines else "no_calls"), {"lines": lines[:20]}


def _ts_non_python_branch_guard(
    raw: bytes, path: str, symbol: str, token: str
) -> tuple[str, dict[str, Any]]:
    lang = multi.language_of(path)
    chunks = [c for c in chunk_file(raw, path) if c.kind != MODULE]
    match = next(
        (c for c in chunks if c.qualname == symbol or c.qualname.rsplit(".", 1)[-1] == symbol),
        None,
    )
    if match is None:
        return "symbol_missing", {"symbol": symbol}
    if lang is not None:
        tree = multi.parse(raw, lang)
        guard_lines: list[int] = []
        for n in _ts_nodes_in_span(tree, match.start_line, match.end_line):
            if n.type in _TS_BRANCH_TYPES:
                cond = n.child_by_field_name("condition") or n.child_by_field_name("value")
                cond_txt = (
                    cond.text.decode("utf-8", "replace")
                    if cond is not None and cond.text
                    else (n.text.decode("utf-8", "replace").splitlines()[0] if n.text else "")
                )
                if token in cond_txt:
                    guard_lines.append(n.start_point[0] + 1)
        return ("guarded" if guard_lines else "unguarded"), {
            "symbol": match.qualname,
            "guard_token": token,
            "lines": sorted(set(guard_lines))[:20],
        }
    u_lang = universal.detect_language(path, allow_tier3=True)
    clean_lines = (
        universal.strip_comments_and_strings(match.text.splitlines(), u_lang)
        if u_lang is not None
        else match.text.splitlines()
    )
    guarded = any(
        re.search(r"\b(if|elsif|elif|unless|when|guard|match|switch|case)\b", ln) and token in ln
        for ln in clean_lines
    )
    return ("guarded" if guarded else "unguarded"), {"symbol": match.qualname}


def _execute_on_bytes(spec: ProbeSpec, raw: bytes) -> tuple[str, dict[str, Any]]:
    if len(raw) > MAX_FILE_BYTES:
        raise ProbeValidationError("target file exceeds 2 MB probe limit")
    if b"\0" in raw:
        raise ProbeValidationError("binary file unsupported")
    source = raw.decode("utf-8", "replace")
    p = spec.params

    if spec.kind == "regex_probe":
        flags = re.IGNORECASE if p.get("ignore_case") else 0
        if "source_regex" in p:
            extracted = _extract_source_regexes(source, p["source_regex"], p.get("symbol"))
            if not extracted:
                return "regex_not_found", {"extracted": []}
            pat_str = extracted[0]
        else:
            pat_str = p["pattern"]
        try:
            compiled = re.compile(pat_str, flags)
        except re.error as err:
            return "invalid_extracted_regex", {"pattern": pat_str, "error": str(err)}
        matched: list[str] = []
        missed: list[str] = []
        for sample in p["test_inputs"]:
            if compiled.search(sample):
                matched.append(sample)
            else:
                missed.append(sample)
        obs = f"match:{','.join(matched) or 'none'}|miss:{','.join(missed) or 'none'}"
        return obs[:MAX_OBSERVATION_CHARS], {
            "pattern": pat_str,
            "matched": matched,
            "missed": missed,
        }

    if spec.kind == "ast_symbol":
        symbol = p["symbol"]
        check = p["check"]
        if spec.path.endswith(".py"):
            try:
                tree = ast.parse(source)
            except SyntaxError as err:
                return "syntax_error", {"error": str(err)}
            node = _find_python_node(tree, symbol)
            if node is None:
                return "symbol_missing", {"symbol": symbol}
            if check == "exists":
                return f"present:{type(node).__name__}", {
                    "symbol": symbol,
                    "line": getattr(node, "lineno", None),
                }
            if check == "signature":
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    args = [a.arg for a in node.args.posonlyargs + node.args.args]
                    kwonly = [a.arg for a in node.args.kwonlyargs]
                    sig = ",".join(args + ([f"*{kw}" for kw in kwonly]))
                    return f"args:{sig or 'none'}"[:MAX_OBSERVATION_CHARS], {
                        "args": args,
                        "kwonly": kwonly,
                        "has_vararg": node.args.vararg is not None,
                        "has_kwarg": node.args.kwarg is not None,
                    }
                return "not_a_function", {"node_type": type(node).__name__}
            if check == "contains_name":
                target = p["target"]
                hits = [
                    getattr(n, "lineno", 0)
                    for n in ast.walk(node)
                    if (isinstance(n, ast.Name) and n.id == target)
                    or (isinstance(n, ast.Attribute) and n.attr == target)
                ]
                return ("found" if hits else "absent"), {"target": target, "lines": hits[:20]}
            if check == "contains_literal":
                target = p["target"]
                hits = [
                    getattr(n, "lineno", 0)
                    for n in ast.walk(node)
                    if isinstance(n, ast.Constant) and str(n.value) == target
                ]
                return ("found" if hits else "absent"), {"target": target, "lines": hits[:20]}
            if check == "decorator":
                target = p["target"]
                decs = [ast.unparse(d) for d in getattr(node, "decorator_list", [])]
                matched_decs = [d for d in decs if target in d]
                return ("found" if matched_decs else "absent"), {"decorators": decs}
        return _ts_non_python_ast_symbol(raw, spec.path, symbol, check, p.get("target"))

    if spec.kind == "call_site":
        callee = p["callee"]
        within = p.get("within_symbol")
        keyword = p.get("keyword")
        if spec.path.endswith(".py"):
            try:
                tree = ast.parse(source)
            except SyntaxError as err:
                return "syntax_error", {"error": str(err)}
            scope: ast.AST = tree
            if within:
                node = _find_python_node(tree, within)
                if node is None:
                    return "scope_missing", {"within_symbol": within}
                scope = node
            calls: list[dict[str, Any]] = []
            for n in ast.walk(scope):
                if not isinstance(n, ast.Call):
                    continue
                fn = n.func
                name = (
                    fn.id
                    if isinstance(fn, ast.Name)
                    else fn.attr
                    if isinstance(fn, ast.Attribute)
                    else ""
                )
                if name != callee:
                    continue
                kws = [k.arg for k in n.keywords if k.arg is not None]
                calls.append({"line": n.lineno, "keywords": kws, "argc": len(n.args)})
            if not calls:
                return "no_calls", {"calls": []}
            if keyword:
                with_kw = sum(1 for c in calls if keyword in c["keywords"])
                if with_kw == len(calls):
                    obs = f"all_pass:{keyword}"
                elif with_kw == 0:
                    obs = f"none_pass:{keyword}"
                else:
                    obs = f"some_pass:{keyword}({with_kw}/{len(calls)})"
                return obs[:MAX_OBSERVATION_CHARS], {"calls": calls[:20]}
            return f"calls:{len(calls)}", {"calls": calls[:20]}
        return _ts_non_python_call_site(raw, spec.path, callee, within)

    if spec.kind == "branch_guard":
        symbol = p["symbol"]
        token = p["guard_token"]
        if spec.path.endswith(".py"):
            try:
                tree = ast.parse(source)
            except SyntaxError as err:
                return "syntax_error", {"error": str(err)}
            node = _find_python_node(tree, symbol)
            if node is None:
                return "symbol_missing", {"symbol": symbol}
            guard_lines: list[int] = []
            for n in ast.walk(node):
                if isinstance(n, ast.If):
                    test_src = ast.unparse(n.test)
                    if token in test_src:
                        guard_lines.append(n.lineno)
            return ("guarded" if guard_lines else "unguarded"), {
                "symbol": symbol,
                "guard_token": token,
                "lines": guard_lines[:20],
            }
        return _ts_non_python_branch_guard(raw, spec.path, symbol, token)

    if spec.kind == "text_pattern":
        flags = re.IGNORECASE if p.get("ignore_case") else 0
        compiled = re.compile(p["pattern"], flags)
        lines = source.splitlines()
        sl = p.get("start_line", 1)
        el = p.get("end_line", len(lines))
        matches = [
            i for i in range(max(1, sl), min(len(lines), el) + 1) if compiled.search(lines[i - 1])
        ]
        return ("present" if matches else "absent"), {
            "count": len(matches),
            "lines": matches[:20],
        }

    raise ProbeValidationError(f"unsupported probe kind: {spec.kind}")


def execute_probe_local(root: Path, raw_probe: dict[str, Any]) -> dict[str, Any]:
    """Execute a validated typed probe against a local repository working tree."""
    t0 = time.perf_counter()
    try:
        spec = validate_probe(raw_probe)
    except ProbeValidationError as err:
        return {
            "status": "invalid_probe",
            "observation": None,
            "detail": str(err),
            "seconds": time.perf_counter() - t0,
        }
    root_resolved = root.resolve()
    target = (root_resolved / spec.path).resolve()
    try:
        target.relative_to(root_resolved)
    except ValueError:
        return {
            "status": "invalid_probe",
            "observation": None,
            "detail": "path escapes repository root",
            "seconds": time.perf_counter() - t0,
        }
    if not target.is_file():
        return {
            "status": "source_unavailable",
            "observation": None,
            "detail": f"file not found: {spec.path}",
            "seconds": time.perf_counter() - t0,
        }
    try:
        obs, detail = _execute_on_bytes(spec, target.read_bytes())
    except (OSError, ProbeValidationError) as err:
        return {
            "status": "execution_error",
            "observation": None,
            "detail": str(err),
            "seconds": time.perf_counter() - t0,
        }
    return {
        "schema": PROBE_DSL_SCHEMA,
        "probe_id": spec.id,
        "probe_sha256": spec.digest(),
        "kind": spec.kind,
        "path": spec.path,
        "status": "ok",
        "observation": obs,
        "detail": detail,
        "seconds": round(time.perf_counter() - t0, 6),
    }


def execute_probe_snapshot(snapshot: Any, raw_probe: dict[str, Any]) -> dict[str, Any]:
    """Execute a validated typed probe against a pinned Git Snapshot (from diagnosis.snapshot)."""
    t0 = time.perf_counter()
    try:
        spec = validate_probe(raw_probe)
        raw = snapshot.read(spec.path)
        obs, detail = _execute_on_bytes(spec, raw)
    except Exception as err:
        return {
            "status": "execution_error",
            "observation": None,
            "detail": str(err),
            "seconds": time.perf_counter() - t0,
        }
    return {
        "schema": PROBE_DSL_SCHEMA,
        "probe_id": spec.id,
        "probe_sha256": spec.digest(),
        "kind": spec.kind,
        "path": spec.path,
        "status": "ok",
        "observation": obs,
        "detail": detail,
        "seconds": round(time.perf_counter() - t0, 6),
    }


def validate_two_stage_proposal(
    stage1: dict[str, Any],
    stage2: dict[str, Any],
    *,
    allowed_paths: set[str],
    allowed_evidence_ids: set[str],
) -> dict[str, Any]:
    """Validate separated Stage-1 hypotheses and Stage-2 typed DSL probes before execution.

    Returns a structured contract audit including discriminating-power flags and a public
    `diagnosis.policy.State` ready for sequential investigation replay.
    """
    hyps = stage1.get("hypotheses")
    if not isinstance(hyps, list) or not 2 <= len(hyps) <= 8:
        raise ProbeValidationError("stage1 requires 2-8 hypotheses")
    hyp_ids: list[str] = []
    for h in hyps:
        if not isinstance(h, dict) or set(h) != {"id", "claim", "evidence_ids"}:
            raise ProbeValidationError("each hypothesis needs exactly id, claim, evidence_ids")
        hid = h["id"]
        if not isinstance(hid, str) or not hid or hid in hyp_ids:
            raise ProbeValidationError(f"invalid or duplicate hypothesis id: {hid!r}")
        if not isinstance(h["claim"], str) or not h["claim"].strip():
            raise ProbeValidationError(f"hypothesis {hid!r} requires a claim")
        eids = h["evidence_ids"]
        if not isinstance(eids, list) or any(e not in allowed_evidence_ids for e in eids):
            raise ProbeValidationError(f"hypothesis {hid!r} cites unknown evidence_id")
        hyp_ids.append(hid)

    probes_raw = stage2.get("probes")
    if not isinstance(probes_raw, list) or not 2 <= len(probes_raw) <= 8:
        raise ProbeValidationError("stage2 requires 2-8 probes")

    validated_probes: list[dict[str, Any]] = []
    actions: list[Action] = []
    non_discriminating: list[str] = []
    seen_ids: set[str] = set()
    hyp_set = set(hyp_ids)

    for entry in probes_raw:
        if not isinstance(entry, dict):
            raise ProbeValidationError("probe entry must be an object")
        spec = validate_probe(entry, allowed_paths=allowed_paths)
        if spec.id in seen_ids:
            raise ProbeValidationError(f"duplicate probe id: {spec.id!r}")
        seen_ids.add(spec.id)
        preds = entry.get("predictions")
        if (
            not isinstance(preds, dict)
            or set(preds) != hyp_set
            or any(
                not isinstance(v, str) or not v.strip() or len(v) > MAX_OBSERVATION_CHARS
                for v in preds.values()
            )
        ):
            raise ProbeValidationError(
                f"probe {spec.id!r} must predict a 1-{MAX_OBSERVATION_CHARS} char category for every hypothesis"
            )
        if len(set(preds.values())) < 2:
            non_discriminating.append(spec.id)
        actions.append(
            Action(
                id=spec.id,
                description=spec.description,
                expected=dict(preds),
                estimated_seconds=spec.estimated_seconds,
            )
        )
        validated_probes.append(
            {**spec.to_dict(), "predictions": dict(preds), "sha256": spec.digest()}
        )

    indistinguishable: list[tuple[str, str]] = []
    for i, h1 in enumerate(hyp_ids):
        for h2 in hyp_ids[i + 1 :]:
            if all(a.expected[h1] == a.expected[h2] for a in actions):
                indistinguishable.append((h1, h2))

    prior = {hid: 1.0 / len(hyp_ids) for hid in hyp_ids}
    state = State(
        issue=str(stage1.get("issue", "")),
        beliefs=prior,
        actions=tuple(actions),
    )
    return {
        "schema": PROBE_DSL_SCHEMA,
        "hypotheses": hyps,
        "probes": validated_probes,
        "state": state.to_dict(),
        "non_discriminating_probes": non_discriminating,
        "indistinguishable_pairs": [list(p) for p in indistinguishable],
        "discriminating": not non_discriminating and not indistinguishable,
    }


STAGE1_INSTRUCTIONS = """Stage 1 — Competing Hypotheses Only (no code or probes yet).
Return ONLY one JSON object with keys: id, context_sha256, hypotheses.
- hypotheses: 2-6 objects, each with exactly: id, claim, evidence_ids.
- evidence_ids must cite source action IDs present in context, or [].
- Claims must be genuinely competing explanations for the reported symptom.
"""

STAGE2_INSTRUCTIONS = """Stage 2 — Typed Diagnostic Probes (no raw Python scripts).
Given the frozen Stage-1 hypotheses and public source context, return ONLY one JSON object
with keys: id, context_sha256, probes.
Each probe must use one of the five typed read-only operators:
1. regex_probe: {source_regex | pattern, test_inputs: [...], ignore_case?, symbol?}
   Observation format: "match:<csv or none>|miss:<csv or none>"
2. ast_symbol: {symbol, check: exists|signature|contains_name|contains_literal|decorator, target?}
   Observation format: "present:<kind>" / "symbol_missing" / "args:<csv>" / "found" / "absent"
3. call_site: {callee, within_symbol?, keyword?}
   Observation format: "all_pass:<kw>" / "none_pass:<kw>" / "some_pass:<kw>(m/n)" / "calls:<n>" / "no_calls"
4. branch_guard: {symbol, guard_token}
   Observation format: "guarded" / "unguarded" / "symbol_missing"
5. text_pattern: {pattern, ignore_case?, start_line?, end_line?}
   Observation format: "present" / "absent"

Every probe object must have: id, kind, path (from context), description, params, estimated_seconds,
and predictions mapping EVERY Stage-1 hypothesis ID to its exact predicted observation string.
Ensure every probe distinguishes at least two hypotheses.
"""
