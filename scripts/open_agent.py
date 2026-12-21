"""Open-weight models as bug localizers through a vLLM server (ADR 0033, open-model tier).

The agent gets the same three read-only abilities Claude Code gets in scripts/frontier.py: list
files by glob, search file contents, and read a range of lines. Every path is confined to the
bug's checkout. The single-call variant gets no tools. The server is any OpenAI-compatible
endpoint, normally `vllm serve` on the PACE node the job runs on, named by OPEN_MODEL_URL.
"""

from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.request
from pathlib import Path

from allfather.parsing.symbols import EXTENSIONS

MAX_TURNS = 40
MAX_RESULTS = 200
MAX_LINES = 400
SOURCE = {
    *EXTENSIONS,
    ".md",
    ".toml",
    ".json",
    ".yaml",
    ".yml",
    ".cfg",
}
TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "list_files",
            "description": "List files in the repository matching a glob pattern, such as src/**/*.py.",
            "parameters": {
                "type": "object",
                "properties": {"pattern": {"type": "string"}},
                "required": ["pattern"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "grep",
            "description": "Search file contents with a regular expression; optionally only files matching a glob.",
            "parameters": {
                "type": "object",
                "properties": {"pattern": {"type": "string"}, "glob": {"type": "string"}},
                "required": ["pattern"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "Read lines start_line to end_line (1-based, inclusive) of a file.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "start_line": {"type": "integer"},
                    "end_line": {"type": "integer"},
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "answer",
            "description": "Give the final answer: the functions or methods that must change, at most 10, the most likely first. Call this once, when you are done.",
            "parameters": {
                "type": "object",
                "properties": {
                    "functions": {
                        "type": "array",
                        "maxItems": 10,
                        "items": {
                            "type": "object",
                            "properties": {"file": {"type": "string"}, "name": {"type": "string"}},
                            "required": ["file", "name"],
                        },
                    }
                },
                "required": ["functions"],
            },
        },
    },
]
READ_TOOLS = {
    "list_files",
    "grep",
    "read_file",
    "locate_bug",
    "inspect_symbol",
    "call_neighbors",
    "run_probe",
}
LOCALIZER_MODES = ("none", "raw_tool", "calibrated_tool", "calibrated_probe_tool")

LOCALIZER_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "locate_bug",
            "description": (
                "Rank candidate functions and files in the repository for a bug description "
                "using Allfather's offline learned ranker."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string"},
                    "top_k": {"type": "integer"},
                    "scope": {"type": "string"},
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "inspect_symbol",
            "description": "Read the exact source lines, callers, and callees of a 'path::qualname' symbol.",
            "parameters": {
                "type": "object",
                "properties": {
                    "symbol_id": {"type": "string"},
                    "context_lines": {"type": "integer"},
                },
                "required": ["symbol_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "call_neighbors",
            "description": "List resolved callers and callees of a 'path::qualname' symbol.",
            "parameters": {
                "type": "object",
                "properties": {
                    "symbol_id": {"type": "string"},
                    "depth": {"type": "integer"},
                },
                "required": ["symbol_id"],
            },
        },
    },
]

PROBE_TOOL = {
    "type": "function",
    "function": {
        "name": "run_probe",
        "description": (
            "Run a read-only typed diagnostic probe (regex_probe, ast_symbol, call_site, "
            "branch_guard, text_pattern) on a repository file."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "id": {"type": "string"},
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
                "path": {"type": "string"},
                "description": {"type": "string"},
                "params": {"type": "object"},
            },
            "required": ["id", "kind", "path", "description", "params"],
        },
    },
}


def tools_for_mode(localizer_mode: str) -> list[dict]:
    if localizer_mode not in LOCALIZER_MODES:
        raise ValueError(f"unknown localizer_mode: {localizer_mode}")
    if localizer_mode == "none":
        return TOOLS
    extra = list(LOCALIZER_TOOLS)
    if localizer_mode == "calibrated_probe_tool":
        extra.append(PROBE_TOOL)
    return [*TOOLS[:-1], *extra, TOOLS[-1]]


FINAL = "You have used every turn. Give your final answer now, as JSON only, in the shape the first message asked for."


def inside(root: Path, rel: str) -> Path | None:
    path = (root / rel.lstrip("/")).resolve()
    return path if path.is_relative_to(root.resolve()) and path.is_file() else None


def matches(root: Path, pattern: str | None) -> list[Path]:
    pattern = pattern or "**/*"
    if (
        ".." in Path(pattern).parts
        or Path(pattern).is_absolute()
        or pattern.startswith(("/", "\\"))
    ):
        return []
    base = root.resolve()
    try:
        found = list(root.glob(pattern))
    except (NotImplementedError, ValueError):
        return []
    return sorted(p for p in found if p.is_file() and p.resolve().is_relative_to(base))


def list_files(root: Path, pattern: str) -> str:
    found = [p.relative_to(root).as_posix() for p in matches(root, pattern)]
    return "\n".join(found[:MAX_RESULTS]) + (
        f"\n... {len(found) - MAX_RESULTS} more" if len(found) > MAX_RESULTS else ""
    )


def grep(root: Path, pattern: str, glob: str | None) -> str:
    try:
        rx = re.compile(pattern)
    except re.error as exc:
        return f"invalid pattern: {exc}"
    hits = []
    for p in matches(root, glob):
        if p.suffix.lower() not in SOURCE or p.stat().st_size > 1_000_000:
            continue
        for n, line in enumerate(p.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            if rx.search(line):
                hits.append(f"{p.relative_to(root).as_posix()}:{n}: {line.strip()[:200]}")
                if len(hits) >= MAX_RESULTS:
                    return "\n".join(hits) + "\n... more matches not shown"
    return "\n".join(hits) or "no matches"


def read_file(root: Path, path: str, start: int | None, end: int | None) -> str:
    target = inside(root, path)
    if target is None:
        return f"no such file: {path}"
    lines = target.read_text(encoding="utf-8", errors="replace").splitlines()
    first = max(1, start or 1)
    last = min(len(lines), end or first + MAX_LINES - 1, first + MAX_LINES - 1)
    return "\n".join(f"{i}: {lines[i - 1]}" for i in range(first, last + 1))


def line_number(value: object) -> int | None:
    try:
        return int(float(value)) if value is not None and str(value).strip() else None
    except (TypeError, ValueError):
        return None


ALIASES = {
    "search": "grep",
    "find": "grep",
    "search_files": "grep",
    "list_file": "list_files",
    "print_tree": "list_files",
    "ls": "list_files",
    "open": "read_file",
    "cat": "read_file",
}


def text_of(message: dict) -> str:
    return (
        message.get("content") or message.get("reasoning_content") or message.get("reasoning") or ""
    )


def call_tool(
    root: Path,
    name: str,
    raw: str,
    *,
    engine=None,
    localizer_mode: str = "none",
    telemetry: dict | None = None,
) -> str:
    name = ALIASES.get(name, name)
    try:
        args = json.loads(raw or "{}")
    except json.JSONDecodeError:
        return "arguments were not valid JSON"
    if not isinstance(args, dict):
        return "arguments must be a JSON object"
    try:
        if name == "list_files":
            return list_files(root, str(args.get("pattern") or args.get("path") or "**/*"))
        if name == "grep":
            pattern = args.get("pattern") or args.get("query") or args.get("regex") or ""
            return grep(root, str(pattern), args.get("glob") or args.get("include"))
        if name == "read_file":
            return read_file(
                root,
                str(args.get("path", "")),
                line_number(args.get("start_line")),
                line_number(args.get("end_line")),
            )
        if name == "locate_bug" and engine is not None and localizer_mode != "none":
            q = str(args.get("query") or "")
            k = max(1, min(int(args.get("top_k") or 10), 20))
            scope = args.get("scope") or None
            res = engine.locate(q, top_k_results=k, scope=scope)
            if telemetry is not None:
                telemetry["localizer_calls"] = telemetry.get("localizer_calls", 0) + 1
                telemetry["localizer_ms"] = round(
                    telemetry.get("localizer_ms", 0.0) + res.index_ms + res.query_ms, 1
                )
                if telemetry.get("initial_band") is None:
                    telemetry["initial_confidence"] = res.diagnostics.confidence
                    telemetry["initial_band"] = res.diagnostics.confidence_band
                    telemetry["initial_top_k"] = [h.id for h in res.hits[:10]]
            if localizer_mode == "raw_tool":
                payload = {
                    "hits": [
                        {
                            "id": h.id,
                            "path": h.path,
                            "qualname": h.qualname,
                            "start_line": h.start_line,
                            "end_line": h.end_line,
                        }
                        for h in res.hits
                    ],
                    "files": [f.path for f in res.files[:10]],
                }
            else:
                payload = res.to_dict(include_text=False)
            return json.dumps(payload, indent=2)
        if name == "inspect_symbol" and engine is not None and localizer_mode != "none":
            info = engine.inspect_symbol(
                str(args.get("symbol_id", "")),
                context_lines=max(0, min(int(args.get("context_lines") or 0), 30)),
            )
            return json.dumps(info, indent=2) if info is not None else "symbol not found"
        if name == "call_neighbors" and engine is not None and localizer_mode != "none":
            info = engine.call_neighbors(
                str(args.get("symbol_id", "")),
                depth=max(1, min(int(args.get("depth") or 1), 3)),
            )
            return json.dumps(info, indent=2) if info is not None else "symbol not found"
        if name == "run_probe" and localizer_mode == "calibrated_probe_tool":
            from allfather.diagnosis.probes import execute_probe_local

            out = execute_probe_local(root, args)
            if telemetry is not None:
                telemetry["probe_calls"] = telemetry.get("probe_calls", 0) + 1
            return json.dumps(out, indent=2)
    except Exception as exc:  # noqa: BLE001
        return f"the tool failed: {type(exc).__name__}: {exc}"
    return f"unknown tool {name}"


def chat(model: str, messages: list[dict], tools: list[dict] | None) -> dict:
    body = {"model": model, "messages": messages, "temperature": 0, "max_tokens": 4096}
    if tools:
        body["tools"] = tools
    request = urllib.request.Request(
        f"{os.environ['OPEN_MODEL_URL'].rstrip('/')}/v1/chat/completions",
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=600) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as exc:
        message = exc.read().decode("utf-8", "replace")
        if exc.code == 400 and re.search(
            r"context|maximum.{0,40}length|too long|max_model_len", message, re.I
        ):
            raise ContextFull(message[:300]) from exc
        raise


class ContextFull(RuntimeError):
    pass


def run(
    prompt: str,
    cwd: Path,
    model: str,
    agent: bool,
    parse_answer,
    *,
    localizer_mode: str = "none",
    assets_dir: Path | None = None,
) -> dict:
    active_tools = tools_for_mode(localizer_mode) if agent else None
    engine = None
    if agent and localizer_mode != "none":
        from allfather.local import LocalEngine, default_assets_dir

        engine = LocalEngine(cwd, assets_dir=assets_dir or default_assets_dir())
    telemetry: dict[str, object] = {
        "localizer_mode": localizer_mode,
        "localizer_calls": 0,
        "localizer_ms": 0.0,
        "probe_calls": 0,
        "initial_confidence": None,
        "initial_band": None,
        "initial_top_k": None,
    }
    messages = [{"role": "user", "content": prompt}]
    tokens = {"prompt_tokens": 0, "completion_tokens": 0}
    tools_used: list[str] = []
    start = time.perf_counter()
    for turn in range(1, (MAX_TURNS if agent else 1) + 1):
        try:
            reply = chat(model, messages, active_tools)
        except ContextFull as exc:
            return {
                "answer": None,
                "model": model,
                "cost_usd": None,
                "usage": tokens | {"gpu_seconds": round(time.perf_counter() - start, 1)},
                "turns": turn,
                "tools": sorted(set(tools_used)),
                "error": None,
                "no_answer": f"context full at turn {turn}: {exc}",
                **(telemetry if localizer_mode != "none" else {}),
            }
        for k in tokens:
            tokens[k] += (reply.get("usage") or {}).get(k, 0)
        message = reply["choices"][0]["message"]
        calls = message.get("tool_calls") or []
        if not calls:
            return {
                "answer": parse_answer(text_of(message)),
                "model": reply.get("model", model),
                "cost_usd": None,
                "usage": tokens | {"gpu_seconds": round(time.perf_counter() - start, 1)},
                "turns": turn,
                "tools": sorted(set(tools_used)),
                "error": None,
                **(telemetry if localizer_mode != "none" else {}),
            }
        for c in calls:
            tools_used.append(c["function"]["name"])
        given = next((a for c in calls if (a := handed_in(c)) is not None), None)
        if given is not None:
            return {
                "answer": given,
                "model": reply.get("model", model),
                "cost_usd": None,
                "usage": tokens | {"gpu_seconds": round(time.perf_counter() - start, 1)},
                "turns": turn,
                "tools": sorted(set(tools_used)),
                "error": None,
                **(telemetry if localizer_mode != "none" else {}),
            }
        messages.append(
            {"role": "assistant", "content": message.get("content") or "", "tool_calls": calls}
        )
        for c in calls:
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": c["id"],
                    "content": call_tool(
                        cwd,
                        c["function"]["name"],
                        c["function"].get("arguments", ""),
                        engine=engine,
                        localizer_mode=localizer_mode,
                        telemetry=telemetry,
                    )[:20000],
                }
            )
    messages.append({"role": "user", "content": FINAL})
    try:
        reply = chat(model, messages, None)
        last = parse_answer(text_of(reply["choices"][0]["message"]))
        for k in tokens:
            tokens[k] += (reply.get("usage") or {}).get(k, 0)
    except ContextFull:
        last = None
    return {
        "answer": last,
        "model": model,
        "cost_usd": None,
        "usage": tokens | {"gpu_seconds": round(time.perf_counter() - start, 1)},
        "turns": MAX_TURNS + 1,
        "tools": sorted(set(tools_used)),
        "error": None,
        **({} if last else {"no_answer": f"no answer after {MAX_TURNS} turns and a final request"}),
        **(telemetry if localizer_mode != "none" else {}),
    }


def handed_in(call: dict) -> dict | None:
    if call["function"]["name"] in READ_TOOLS:
        return None
    try:
        args = json.loads(call["function"].get("arguments") or "{}")
    except json.JSONDecodeError:
        return None
    functions = args.get("functions") if isinstance(args, dict) else None
    if not isinstance(functions, list):
        return None
    return {
        "functions": [
            {"file": str(f["file"]), "name": str(f["name"])}
            for f in functions[:10]
            if isinstance(f, dict) and f.get("file") and f.get("name")
        ]
    }
