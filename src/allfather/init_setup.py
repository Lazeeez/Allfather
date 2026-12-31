"""One-command MCP & coding-agent setup (`allfather init`).

Detects and safely merges Allfather's 10-tool MCP server configuration into Claude Code,
Cursor, VS Code, Codex, and Windsurf config files, plus optional agent usage guidance.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

SUPPORTED_TARGETS = ("claude", "cursor", "vscode", "codex", "windsurf")

_RULES_START = "<!-- allfather:start -->"
_RULES_END = "<!-- allfather:end -->"
_RULES_BLOCK = f"""{_RULES_START}
## Code Search & Bug Localization (Allfather MCP)

Prefer Allfather's MCP tools over blind recursive grep loops:
1. Start bug investigations with `get_context_pack` (surgical token-budgeted context) or `locate_bug` (calibrated confidence + call graph + similar past commits + co-change risks).
2. Respect `diagnostics.confidence_band`: when `low` or `uncalibrated`, treat top hits as leads and verify with `search_code`, `find_references`, or `run_probe`.
3. Before finishing edits, call `diff_impact` to check reverse callers, likely forgotten co-changes, and recommended tests.
{_RULES_END}
"""


def _server_spec(
    *,
    command: str,
    args_prefix: list[str],
    repo_arg: str,
    watch: bool,
    rerank: bool,
) -> dict[str, Any]:
    args = [*args_prefix, "mcp", "--path", repo_arg]
    if watch:
        args.append("--watch")
    if rerank:
        args.append("--rerank")
    return {"command": command, "args": args}


def _merge_json_mcp(
    path: Path,
    *,
    root_key: str,
    entry: dict[str, Any],
    dry_run: bool,
) -> dict[str, Any]:
    existing: dict[str, Any] = {}
    existed = path.is_file()
    if existed:
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                existing = raw
        except (OSError, json.JSONDecodeError) as err:
            return {"path": str(path), "status": "error", "error": f"Invalid JSON: {err}"}

    section = existing.get(root_key)
    if not isinstance(section, dict):
        section = {}
    section = {**section, "allfather": entry}
    updated = {**existing, root_key: section}
    rendered = json.dumps(updated, indent=2) + "\n"
    if not dry_run:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(rendered, encoding="utf-8")
    return {
        "path": str(path),
        "status": "would_update" if dry_run else ("updated" if existed else "created"),
        "preview": rendered if dry_run else None,
    }


def _merge_codex_toml(path: Path, entry: dict[str, Any], *, dry_run: bool) -> dict[str, Any]:
    existed = path.is_file()
    text = path.read_text(encoding="utf-8") if existed else ""
    args_toml = ", ".join(json.dumps(a) for a in entry["args"])
    block = (
        f"[mcp_servers.allfather]\ncommand = {json.dumps(entry['command'])}\nargs = [{args_toml}]\n"
    )
    pattern = re.compile(r"(?ms)^\[mcp_servers\.allfather\]\s*\n.*?(?=^\[|\Z)")
    if pattern.search(text):
        new_text = pattern.sub(block, text, count=1)
    else:
        sep = "\n" if text and not text.endswith("\n\n") else ""
        if text and not text.endswith("\n"):
            sep = "\n\n"
        new_text = f"{text}{sep}{block}"
    if not dry_run:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(new_text, encoding="utf-8")
    return {
        "path": str(path),
        "status": "would_update" if dry_run else ("updated" if existed else "created"),
        "preview": block if dry_run else None,
    }


def _is_allfather_hook_entry(entry: Any) -> bool:
    if not isinstance(entry, dict):
        return False
    inner = entry.get("hooks")
    if isinstance(inner, list):
        for h in inner:
            if isinstance(h, dict):
                cmd = str(h.get("command") or "").lower()
                if "allfather" in cmd and "hook" in cmd:
                    return True
    cmd = str(entry.get("command") or "").lower()
    return "allfather" in cmd and "hook" in cmd


def _merge_claude_hook(
    path: Path,
    *,
    hook_command: str,
    dry_run: bool,
) -> dict[str, Any]:
    existing: dict[str, Any] = {}
    existed = path.is_file()
    if existed:
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                existing = raw
        except (OSError, json.JSONDecodeError) as err:
            return {"path": str(path), "status": "error", "error": f"Invalid JSON: {err}"}

    hooks_section = existing.get("hooks")
    hooks_section = dict(hooks_section) if isinstance(hooks_section, dict) else {}

    existing_submit = hooks_section.get("UserPromptSubmit")
    submit_list = list(existing_submit) if isinstance(existing_submit, list) else []

    new_entry = {
        "hooks": [
            {
                "type": "command",
                "command": hook_command,
            }
        ]
    }

    replaced = False
    for i, item in enumerate(submit_list):
        if _is_allfather_hook_entry(item):
            submit_list[i] = new_entry
            replaced = True
            break
    if not replaced:
        submit_list.append(new_entry)

    hooks_section["UserPromptSubmit"] = submit_list
    updated = {**existing, "hooks": hooks_section}
    rendered = json.dumps(updated, indent=2) + "\n"
    if not dry_run:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(rendered, encoding="utf-8")
    return {
        "path": str(path),
        "status": "would_update" if dry_run else ("updated" if existed else "created"),
        "command": hook_command,
        "preview": rendered if dry_run else None,
    }


def _upsert_rules(path: Path, *, dry_run: bool) -> dict[str, Any]:
    existed = path.is_file()
    text = path.read_text(encoding="utf-8") if existed else ""
    pattern = re.compile(
        rf"{re.escape(_RULES_START)}.*?{re.escape(_RULES_END)}\n?",
        re.DOTALL,
    )
    if pattern.search(text):
        new_text = pattern.sub(_RULES_BLOCK, text, count=1)
    elif text:
        sep = "\n" if text.endswith("\n") else "\n\n"
        new_text = f"{text}{sep}{_RULES_BLOCK}"
    else:
        new_text = _RULES_BLOCK
    if not dry_run:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(new_text, encoding="utf-8")
    return {
        "path": str(path),
        "status": "would_update" if dry_run else ("updated" if existed else "created"),
    }


def detect_targets(root: Path) -> list[str]:
    """Detect coding-agent configs already present in `root`; default to claude + cursor + vscode."""
    detected: list[str] = []
    if (
        (root / ".mcp.json").exists()
        or (root / "CLAUDE.md").exists()
        or (root / ".claude").exists()
    ):
        detected.append("claude")
    if (root / ".cursor").exists() or (root / ".cursorrules").exists():
        detected.append("cursor")
    if (root / ".vscode").exists():
        detected.append("vscode")
    if (root / ".codex").exists():
        detected.append("codex")
    if (root / ".windsurf").exists():
        detected.append("windsurf")
    return detected or ["claude", "cursor", "vscode"]


def run_init(
    root: Path,
    *,
    targets: list[str] | None = None,
    command: str = "uvx",
    args_prefix: list[str] | None = None,
    watch: bool = True,
    rerank: bool = False,
    rules: bool = False,
    hook: bool = False,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Configure Allfather MCP across the requested coding agents in `root`."""
    resolved = root.resolve()
    chosen = list(dict.fromkeys(targets)) if targets else detect_targets(resolved)
    invalid = [t for t in chosen if t not in SUPPORTED_TARGETS]
    if invalid:
        raise ValueError(
            f"Unsupported target(s): {', '.join(invalid)}. Choose from: {', '.join(SUPPORTED_TARGETS)}"
        )

    prefix = ["allfather"] if args_prefix is None and command == "uvx" else (args_prefix or [])
    entry = _server_spec(
        command=command,
        args_prefix=prefix,
        repo_arg=".",
        watch=watch,
        rerank=rerank,
    )
    vscode_entry = {"type": "stdio", **entry}

    results: list[dict[str, Any]] = []
    for target in chosen:
        if target == "claude":
            results.append(
                {
                    "target": target,
                    **_merge_json_mcp(
                        resolved / ".mcp.json",
                        root_key="mcpServers",
                        entry=entry,
                        dry_run=dry_run,
                    ),
                }
            )
        elif target == "cursor":
            results.append(
                {
                    "target": target,
                    **_merge_json_mcp(
                        resolved / ".cursor" / "mcp.json",
                        root_key="mcpServers",
                        entry=entry,
                        dry_run=dry_run,
                    ),
                }
            )
        elif target == "vscode":
            results.append(
                {
                    "target": target,
                    **_merge_json_mcp(
                        resolved / ".vscode" / "mcp.json",
                        root_key="servers",
                        entry=vscode_entry,
                        dry_run=dry_run,
                    ),
                }
            )
        elif target == "codex":
            results.append(
                {
                    "target": target,
                    **_merge_codex_toml(
                        resolved / ".codex" / "config.toml", entry, dry_run=dry_run
                    ),
                }
            )
        elif target == "windsurf":
            results.append(
                {
                    "target": target,
                    **_merge_json_mcp(
                        resolved / ".windsurf" / "mcp.json",
                        root_key="mcpServers",
                        entry=entry,
                        dry_run=dry_run,
                    ),
                }
            )

    rules_result: dict[str, Any] | None = None
    if rules:
        target_doc = resolved / ("CLAUDE.md" if (resolved / "CLAUDE.md").exists() else "AGENTS.md")
        rules_result = _upsert_rules(target_doc, dry_run=dry_run)

    hook_result: dict[str, Any] | None = None
    if hook:
        hook_cmd = " ".join([command, *prefix, "hook", "--format", "claude"])
        hook_result = _merge_claude_hook(
            resolved / ".claude" / "settings.local.json",
            hook_command=hook_cmd,
            dry_run=dry_run,
        )

    return {
        "root": str(resolved),
        "dry_run": dry_run,
        "targets": chosen,
        "files": results,
        "rules": rules_result,
        "hook": hook_result,
    }
