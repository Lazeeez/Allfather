"""Bounded source-window proposals using only report text and pinned source structure."""

from __future__ import annotations

import ast
import hashlib
import re
import time

from allfather.diagnosis.snapshot import Snapshot, SnapshotError


def propose(snapshot: Snapshot, issue: str, paths: list[str], *, limit: int = 8) -> dict:
    if not 1 <= limit <= 32 or len(paths) > 6:
        raise ValueError("source planning supports 1–32 actions over at most six files")
    started = time.perf_counter()
    actions, failures, read_bytes = [], [], 0
    # A module filename such as plugins/x/__init__.py is not a mention of every
    # constructor named __init__. Keep explicit standalone method names intact.
    symbol_text = re.sub(r"(?:[\w.-]+/)*[\w.-]+\.(?:py|js|jsx|ts|tsx|go|rs|java)\b", " ", issue)
    mentioned = set(re.findall(r"\b[A-Za-z_]\w*\b", symbol_text))
    explicit = set(re.findall(r"`([A-Za-z_]\w*)`", symbol_text))
    distinctive = {
        name for name in mentioned if len(name) >= 4 and ("_" in name or name.isupper())
    } | explicit
    for path in paths:
        try:
            raw = snapshot.read(path)
            read_bytes += len(raw)
            if b"\0" in raw:
                raise SnapshotError("binary source is unsupported")
            source = raw.decode("utf-8")
            lines = source.splitlines(keepends=True)
            anchors = []
            quoted = [
                line.strip()
                for block in re.findall(r"```[^\n]*\n(.*?)```", issue, re.DOTALL)
                for line in block.splitlines()
                if 12 <= len(line.strip()) <= 200
            ][:32]
            for index, line in enumerate(lines, start=1):
                if line.strip() in quoted:
                    anchors.append((0, index, "quoted source from report"))
            # Source URLs, path:line references, and Python traceback locations.
            for match in re.finditer(r"([A-Za-z0-9_./-]+\.[A-Za-z0-9]+)(?:#L|:)(\d+)", issue):
                mention, line = match.group(1), int(match.group(2))
                if path == mention or path.endswith("/" + mention) or mention.endswith("/" + path):
                    anchors.append((0, line, "report line reference"))
            for match in re.finditer(r'File ["\']([^"\']+)["\'], line (\d+)', issue):
                if match.group(1).endswith(path):
                    anchors.append((0, int(match.group(2)), "report traceback"))
            if path.endswith(".py"):
                try:
                    for node in ast.walk(ast.parse(source)):
                        if (
                            isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
                            and node.name in mentioned
                        ):
                            anchors.append((1, node.lineno, "report names " + node.name))
                        elif isinstance(node, (ast.Name, ast.Attribute)):
                            name = node.id if isinstance(node, ast.Name) else node.attr
                            if name in distinctive:
                                anchors.append((1, node.lineno, "report identifier " + name))
                except (SyntaxError, ValueError, RecursionError):
                    failures.append({"path": path, "status": "structure_unavailable"})
            anchors.append((2, 1, "file overview"))
            for priority, line, reason in anchors:
                if not 1 <= line <= max(1, len(lines)):
                    failures.append(
                        {"path": path, "status": "report_line_out_of_range", "line": line}
                    )
                    continue
                start = max(1, line - 8)
                while start < line and sum(len(s) for s in lines[start - 1 : line]) > 6000:
                    start += 1
                end = min(max(1, len(lines)), start + 59)
                chars, covered_end = 0, start - 1
                for index in range(start - 1, min(end, len(lines))):
                    chars += len(lines[index])
                    if chars > 6000:
                        break
                    covered_end = index + 1
                actions.append(
                    {
                        "kind": "read_span",
                        "path": path,
                        "start_line": start,
                        "max_lines": end - start + 1,
                        "max_chars": 6000,
                        "reason": reason,
                        "priority": priority,
                        "anchor_line": line,
                        "covered_end": covered_end,
                    }
                )
        except (SnapshotError, OSError, UnicodeError) as error:
            failures.append({"path": path, "status": "source_unavailable", "detail": str(error)})
    selected, seen, covered = [], set(), {}
    for action in sorted(actions, key=lambda a: (a["priority"], a["path"], a["start_line"])):
        key = (action["path"], action["start_line"], action["max_lines"])
        if key in seen:
            continue
        seen.add(key)
        # Preserve a new anchor even inside an overlapping window, but avoid
        # repeatedly spending the budget on anchors whose lines are already shown.
        if any(
            start <= action["anchor_line"] <= end for start, end in covered.get(action["path"], [])
        ):
            continue
        covered.setdefault(action["path"], []).append((action["start_line"], action["covered_end"]))
        identity = hashlib.sha256(f"{snapshot.commit}:{key}".encode()).hexdigest()[:16]
        selected.append(
            {k: v for k, v in action.items() if k not in {"priority", "anchor_line", "covered_end"}}
            | {"id": "source-" + identity}
        )
        if len(selected) == limit:
            break
    return {
        "actions": selected,
        "failures": failures,
        "planning_seconds": time.perf_counter() - started,
        "planning_source_bytes": read_bytes,
        "scope": "Heuristic source inspection. Planning reads full bounded files for structure; its cost is included separately. No reference patch, label, runtime outcome or learned hypothesis is used.",
    }


def observe(snapshot: Snapshot, action: dict) -> dict:
    if (
        set(action) != {"id", "kind", "path", "start_line", "max_lines", "max_chars", "reason"}
        or action["kind"] != "read_span"
    ):
        raise ValueError("only declared source-window actions are supported")
    if not 1 <= action["max_lines"] <= 60 or not 1 <= action["max_chars"] <= 6000:
        raise ValueError("source action exceeds observation bounds")
    tick = time.perf_counter()
    try:
        evidence = snapshot.excerpt(
            action["path"],
            start_line=action["start_line"],
            max_lines=action["max_lines"],
            max_chars=action["max_chars"],
        )
        result = {"status": "ok", "evidence": evidence}
    except (SnapshotError, OSError, UnicodeError) as error:
        result = {"status": "source_unavailable", "detail": str(error)}
    return {"action_id": action["id"], **result, "seconds": time.perf_counter() - tick}
