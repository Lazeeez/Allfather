"""Model Context Protocol (MCP) stdio server for Allfather.

Zero external dependencies: implements JSON-RPC 2.0 over stdio (supporting both
Content-Length framing and newline-delimited JSON-RPC) so Claude Code, Codex, Cursor,
Windsurf, VS Code, and Antigravity can invoke Allfather directly on any local repository.
"""

from __future__ import annotations

import importlib.metadata
import json
import sys
from pathlib import Path
from typing import Any, BinaryIO

from allfather.diagnosis.probes import execute_probe_local
from allfather.local import LocalEngine, default_assets_dir, format_context_pack

PROTOCOL_VERSION = "2024-11-05"
try:
    _PACKAGE_VERSION = importlib.metadata.version("allfather")
except importlib.metadata.PackageNotFoundError:
    _PACKAGE_VERSION = "0.2.0"
SERVER_INFO = {"name": "allfather", "version": _PACKAGE_VERSION}
_MAX_MESSAGE_BYTES = 10_000_000


class _FrameError(Exception):
    def __init__(self, message: str, *, framed: bool, code: int = -32700) -> None:
        super().__init__(message)
        self.framed = framed
        self.code = code


TOOL_SCHEMAS: list[dict[str, Any]] = [
    {
        "name": "locate_bug",
        "description": (
            "Rank functions and files in the local repository against a bug report, stack trace, "
            "or symptom description using Allfather's offline universal multi-language learned ranker "
            "(Tree-sitter AST for 6 core languages + structural parser for 40+ languages + universal "
            "block fallback, code-aware BM25, static code embeddings, LambdaMART). Returns calibrated "
            "confidence, retrieval disagreement diagnostics, evidence explanations ('Why #1?'), "
            "line ranges, call-graph neighbors, co-changed files, and related tests."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Bug report, stack trace, error message, or symptom description.",
                },
                "top_k": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 30,
                    "default": 10,
                    "description": "Maximum number of ranked functions and files to return.",
                },
                "scope": {
                    "type": "string",
                    "description": "Optional relative folder path to restrict search (e.g. 'src/auth').",
                },
                "include_tests": {
                    "type": "boolean",
                    "default": False,
                    "description": "Include test files in ranking (excluded by default).",
                },
                "include_text": {
                    "type": "boolean",
                    "default": False,
                    "description": "Include full AST-bounded source code of each returned hit.",
                },
                "format": {
                    "type": "string",
                    "enum": ["json", "context_pack"],
                    "default": "json",
                    "description": "Return structured JSON or a concise Markdown context pack.",
                },
                "listwise": {
                    "type": "boolean",
                    "default": False,
                    "description": "Opt-in Stage-4 BYOK/Ollama listwise reranking over top 10 when configured.",
                },
                "boost_history": {
                    "type": "boolean",
                    "default": False,
                    "description": "Softly boost files touched by similar historical fix commits.",
                },
                "cluster": {
                    "type": "boolean",
                    "default": False,
                    "description": "Promote tightly coupled call/import/co-change siblings into top-10 for multi-file bugs.",
                },
            },
            "required": ["query"],
        },
    },
    {
        "name": "get_context_pack",
        "description": (
            "Build one surgical, token-budgeted context bundle for coding agents: top culprit "
            "functions with exact line ranges, 1-hop caller/callee signatures, calibrated confidence, "
            "similar past Git fix commits, co-change risks, and recommended tests."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Bug report, stack trace, or coding task description.",
                },
                "max_tokens": {
                    "type": "integer",
                    "minimum": 400,
                    "maximum": 24000,
                    "default": 4000,
                    "description": "Approximate token budget for the returned Markdown context pack.",
                },
                "scope": {"type": "string"},
                "include_tests": {"type": "boolean", "default": False},
                "listwise": {"type": "boolean", "default": False},
            },
            "required": ["query"],
        },
    },
    {
        "name": "inspect_symbol",
        "description": (
            "Read the exact AST-bounded source code, line range, callers, and callees of a "
            "function, method, or class identified by 'path::qualname' (or unique qualname)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "symbol_id": {
                    "type": "string",
                    "description": "Symbol ID from locate_bug (e.g. 'src/pkg/mod.py::MyClass.method').",
                },
                "context_lines": {
                    "type": "integer",
                    "minimum": 0,
                    "maximum": 50,
                    "default": 0,
                    "description": "Optional surrounding lines before and after the symbol.",
                },
            },
            "required": ["symbol_id"],
        },
    },
    {
        "name": "call_neighbors",
        "description": (
            "Return resolved callers and callees of a function or method in the repository "
            "call graph up to a bounded depth (1-3)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "symbol_id": {
                    "type": "string",
                    "description": "Symbol ID ('path::qualname').",
                },
                "depth": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 3,
                    "default": 1,
                },
                "include_tests": {
                    "type": "boolean",
                    "default": False,
                },
            },
            "required": ["symbol_id"],
        },
    },
    {
        "name": "run_probe",
        "description": (
            "Execute a safe, read-only, deterministic typed diagnostic probe "
            "(regex_probe, ast_symbol, call_site, branch_guard, text_pattern) against a "
            "repository file without running arbitrary repository code."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "id": {"type": "string", "description": "Short probe identifier (e.g. 'p1')."},
                "kind": {
                    "type": "string",
                    "enum": [
                        "regex_probe",
                        "ast_symbol",
                        "call_site",
                        "branch_guard",
                        "text_pattern",
                    ],
                },
                "path": {"type": "string", "description": "Relative repository file path."},
                "description": {"type": "string", "description": "What this probe checks."},
                "params": {
                    "type": "object",
                    "description": "Operator-specific parameters for the typed probe.",
                },
            },
            "required": ["id", "kind", "path", "description", "params"],
        },
    },
    {
        "name": "repo_status",
        "description": (
            "Synchronize and report local index status: indexed files, symbols, languages, "
            "model readiness, and incremental cache hits."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "scope": {"type": "string"},
                "include_tests": {"type": "boolean", "default": False},
            },
        },
    },
    {
        "name": "search_code",
        "description": (
            "Dual-mode structured code search across all programming languages (including top-level "
            "module code). Supports structured filters (`lang:cpp|ts|py|rb|cs|kt|swift|...`, "
            "`path:src/auth`, `-path:vendor`, `file:router`, `kind:function|method|class|module`, "
            "`sym:handle*`, `calls:foo`, `calledby:bar`, `imports:http`, `tests:yes|only|no`), "
            "inline `/regex/` patterns, and hybrid BM25 + static-embedding ranking on natural language terms."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Structured query with optional filters, /regex/, and search terms.",
                },
                "top_k": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 50,
                    "default": 20,
                },
                "scope": {"type": "string"},
                "regex": {"type": "boolean", "default": False},
                "case_sensitive": {"type": "boolean", "default": False},
                "include_modules": {"type": "boolean", "default": True},
            },
            "required": ["query"],
        },
    },
    {
        "name": "find_references",
        "description": (
            "Find comment- and string-immune symbol references across all programming languages, "
            "returning exact file:line, match kind (definition/call/reference), enclosing function, "
            "and source snippet."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "symbol": {
                    "type": "string",
                    "description": "Symbol name or 'path::qualname' to search references for.",
                },
                "scope": {"type": "string"},
                "include_tests": {"type": "boolean", "default": True},
                "limit": {"type": "integer", "minimum": 1, "maximum": 100, "default": 50},
            },
            "required": ["symbol"],
        },
    },
    {
        "name": "co_change_neighbors",
        "description": (
            "Return files that frequently co-change in Git history with a target file or symbol, "
            "plus companion test files, resolved AST import dependencies, recent commits, and churn."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "target": {
                    "type": "string",
                    "description": "Relative file path ('src/auth.py') or symbol ID ('src/auth.py::fn').",
                },
                "limit": {"type": "integer", "minimum": 1, "maximum": 25, "default": 8},
                "include_tests": {"type": "boolean", "default": True},
            },
            "required": ["target"],
        },
    },
    {
        "name": "diff_impact",
        "description": (
            "Analyze uncommitted local git changes (or a commit/branch diff) to identify modified "
            "AST symbols, downstream callers, reverse importers, likely forgotten co-changed files, "
            "and recommended tests to run."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "ref": {
                    "type": "string",
                    "description": "Optional git ref/range (e.g. 'main...HEAD'). Omit for working tree.",
                },
                "depth": {"type": "integer", "minimum": 1, "maximum": 3, "default": 2},
                "limit": {"type": "integer", "minimum": 1, "maximum": 30, "default": 15},
            },
        },
    },
]


class MCPServer:
    """Stateful MCP request dispatcher backed by a warm incremental LocalEngine."""

    def __init__(
        self,
        root: Path,
        *,
        assets_dir: Path | None = None,
        use_semantic: bool = True,
        rerank_adapter: Path | None = None,
    ) -> None:
        self.engine = LocalEngine(
            root=root,
            assets_dir=assets_dir or default_assets_dir(),
            use_semantic=use_semantic,
            rerank_adapter=rerank_adapter,
        )

    def handle_message(self, msg: Any) -> dict[str, Any] | None:
        if not isinstance(msg, dict):
            return {
                "jsonrpc": "2.0",
                "id": None,
                "error": {"code": -32600, "message": "Invalid Request: expected JSON object"},
            }
        method = msg.get("method")
        if "id" not in msg:
            return None
        req_id = msg.get("id")
        raw_params = msg.get("params")
        params = raw_params if isinstance(raw_params, dict) else {}

        if req_id is None and isinstance(method, str) and method.startswith("notifications/"):
            return None

        if method == "initialize":
            client_ver = params.get("protocolVersion") or PROTOCOL_VERSION
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "protocolVersion": client_ver,
                    "capabilities": {"tools": {}},
                    "serverInfo": SERVER_INFO,
                },
            }

        if method == "ping":
            return {"jsonrpc": "2.0", "id": req_id, "result": {}}

        if method == "tools/list":
            return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOL_SCHEMAS}}

        if method == "tools/call":
            name = params.get("name")
            arguments = params.get("arguments") or {}
            try:
                text, is_error = self._call_tool(str(name), arguments)
            except Exception as err:
                text, is_error = json.dumps({"error": str(err)}), True
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": text}],
                    "isError": is_error,
                },
            }

        if req_id is None:
            return None
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32601, "message": f"Method not found: {method}"},
        }

    def _call_tool(self, name: str, args: dict[str, Any]) -> tuple[str, bool]:
        if name == "locate_bug":
            query = str(args.get("query", ""))
            if not query.strip():
                return json.dumps({"error": "query must be nonempty"}), True
            top_k = max(1, min(int(args.get("top_k", 10)), 30))
            include_tests = bool(args.get("include_tests", False))
            include_text = bool(args.get("include_text", False))
            scope = args.get("scope") or None
            fmt = str(args.get("format", "json"))
            res = self.engine.locate(
                query,
                top_k_results=top_k,
                include_tests=include_tests,
                scope=scope,
                include_text=include_text or fmt == "context_pack",
                listwise=bool(args.get("listwise", False)),
                boost_history=bool(args.get("boost_history", False)),
                cluster=bool(args.get("cluster", False)),
            )
            if fmt == "context_pack":
                return format_context_pack(res, query, max_functions=min(top_k, 8)), False
            return json.dumps(res.to_dict(include_text=include_text), indent=2), False

        if name == "get_context_pack":
            query = str(args.get("query", ""))
            if not query.strip():
                return json.dumps({"error": "query must be nonempty"}), True
            pack = self.engine.build_context_pack(
                query,
                max_tokens=max(400, min(int(args.get("max_tokens", 4000)), 24_000)),
                include_tests=bool(args.get("include_tests", False)),
                scope=args.get("scope") or None,
                listwise=bool(args.get("listwise", False)),
            )
            return json.dumps(pack, indent=2), False

        if name == "inspect_symbol":
            symbol_id = str(args.get("symbol_id", ""))
            if not symbol_id:
                return json.dumps({"error": "symbol_id is required"}), True
            ctx = max(0, min(int(args.get("context_lines", 0)), 50))
            info = self.engine.inspect_symbol(symbol_id, context_lines=ctx)
            if info is None:
                return json.dumps({"error": f"symbol not found or ambiguous: {symbol_id}"}), True
            return json.dumps(info, indent=2), False

        if name == "call_neighbors":
            symbol_id = str(args.get("symbol_id", ""))
            if not symbol_id:
                return json.dumps({"error": "symbol_id is required"}), True
            depth = max(1, min(int(args.get("depth", 1)), 3))
            include_tests = bool(args.get("include_tests", False))
            info = self.engine.call_neighbors(symbol_id, include_tests=include_tests, depth=depth)
            if info is None:
                return json.dumps({"error": f"symbol not found: {symbol_id}"}), True
            return json.dumps(info, indent=2), False

        if name == "run_probe":
            out = execute_probe_local(self.engine.root, args)
            return json.dumps(out, indent=2), out.get("status") != "ok"

        if name == "repo_status":
            info = self.engine.status(
                include_tests=bool(args.get("include_tests", False)),
                scope=args.get("scope") or None,
            )
            return json.dumps(info, indent=2), False

        if name == "search_code":
            query = str(args.get("query", ""))
            if not query.strip():
                return json.dumps({"error": "query must be nonempty"}), True
            out = self.engine.search_code(
                query,
                top_k_results=max(1, min(int(args.get("top_k", 20)), 50)),
                scope=args.get("scope") or None,
                regex=bool(args.get("regex", False)),
                case_sensitive=bool(args.get("case_sensitive", False)),
                include_modules=bool(args.get("include_modules", True)),
            )
            return json.dumps(out, indent=2), "error" in out

        if name == "find_references":
            symbol = str(args.get("symbol", ""))
            if not symbol.strip():
                return json.dumps({"error": "symbol is required"}), True
            out = self.engine.find_references(
                symbol,
                scope=args.get("scope") or None,
                include_tests=bool(args.get("include_tests", True)),
                limit=max(1, min(int(args.get("limit", 50)), 100)),
            )
            return json.dumps(out, indent=2), False

        if name == "co_change_neighbors":
            target = str(args.get("target", ""))
            if not target.strip():
                return json.dumps({"error": "target is required"}), True
            out = self.engine.co_change_neighbors(
                target,
                limit=max(1, min(int(args.get("limit", 8)), 25)),
                include_tests=bool(args.get("include_tests", True)),
            )
            return json.dumps(out, indent=2), False

        if name == "diff_impact":
            out = self.engine.diff_impact(
                ref=args.get("ref") or None,
                depth=max(1, min(int(args.get("depth", 2)), 3)),
                limit=max(1, min(int(args.get("limit", 15)), 30)),
            )
            return json.dumps(out, indent=2), False

        return json.dumps({"error": f"unknown tool: {name}"}), True


def _read_message(stream: BinaryIO) -> tuple[dict[str, Any] | None, bool]:
    """Read one JSON-RPC message; returns (message, framed_with_content_length)."""
    while True:
        line = stream.readline()
        if not line:
            return None, False
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith((b"{", b"[")):
            try:
                parsed = json.loads(stripped.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as err:
                raise _FrameError(f"Parse error: {err}", framed=False, code=-32700) from err
            if not isinstance(parsed, dict):
                raise _FrameError(
                    "Invalid Request: expected JSON object", framed=False, code=-32600
                )
            return parsed, False
        headers: dict[str, str] = {}
        while True:
            decoded = line.decode("ascii", errors="replace").strip()
            if not decoded:
                break
            if ":" in decoded:
                k, v = decoded.split(":", 1)
                headers[k.strip().lower()] = v.strip()
            line = stream.readline()
            if not line:
                return None, True
        raw_len = headers.get("content-length", "0")
        try:
            length = int(raw_len)
        except ValueError as err:
            raise _FrameError(
                f"Invalid Content-Length: {raw_len!r}", framed=True, code=-32600
            ) from err
        if length <= 0:
            if length < 0:
                raise _FrameError(f"Invalid Content-Length: {length}", framed=True, code=-32600)
            return None, True
        if length > _MAX_MESSAGE_BYTES:
            raise _FrameError("Message too large", framed=True, code=-32600)
        body = stream.read(length)
        if not body:
            return None, True
        try:
            parsed = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as err:
            raise _FrameError(f"Parse error: {err}", framed=True, code=-32700) from err
        if not isinstance(parsed, dict):
            raise _FrameError("Invalid Request: expected JSON object", framed=True, code=-32600)
        return parsed, True


def _write_message(stream: BinaryIO, payload: dict[str, Any], framed: bool) -> None:
    raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    if framed:
        header = f"Content-Length: {len(raw)}\r\n\r\n".encode("ascii")
        stream.write(header + raw)
    else:
        stream.write(raw + b"\n")
    stream.flush()


def serve_stdio(
    root: Path,
    *,
    assets_dir: Path | None = None,
    use_semantic: bool = True,
    rerank_adapter: Path | None = None,
    watch: bool = False,
    stdin: BinaryIO | None = None,
    stdout: BinaryIO | None = None,
) -> int:
    server = MCPServer(
        root,
        assets_dir=assets_dir,
        use_semantic=use_semantic,
        rerank_adapter=rerank_adapter,
    )
    if watch:
        server.engine.start_watcher()
    inp = stdin or sys.stdin.buffer
    out = stdout or sys.stdout.buffer
    try:
        while True:
            try:
                msg, framed = _read_message(inp)
            except _FrameError as err:
                _write_message(
                    out,
                    {
                        "jsonrpc": "2.0",
                        "id": None,
                        "error": {"code": err.code, "message": str(err)},
                    },
                    framed=err.framed,
                )
                continue
            except json.JSONDecodeError as err:
                _write_message(
                    out,
                    {
                        "jsonrpc": "2.0",
                        "id": None,
                        "error": {"code": -32700, "message": f"Parse error: {err}"},
                    },
                    framed=False,
                )
                continue
            if msg is None:
                return 0
            reply = server.handle_message(msg)
            if reply is not None:
                _write_message(out, reply, framed=framed)
    finally:
        server.engine.close()
