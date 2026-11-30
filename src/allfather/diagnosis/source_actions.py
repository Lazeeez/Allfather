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
    for path in paths:
        try:
            raw = snapshot.read(path)
            read_bytes += len(raw)
            if b"\0" in raw:
                raise SnapshotError("binary source is unsupported")
            source = raw.decode("utf-8")
            lines = source.splitlines()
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
                        if isinstance(
                            node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
                        ) and re.search(r"(?<!\w)" + re.escape(node.name) + r"(?!\w)", issue):
                            anchors.append((1, node.lineno, "report names " + node.name))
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
                end = min(max(1, len(lines)), start + 59)
                actions.append(
                    {
                        "kind": "read_span",
                        "path": path,
                        "start_line": start,
                        "max_lines": end - start + 1,
                        "max_chars": 6000,
                        "reason": reason,
                        "priority": priority,
                    }
                )
        except (SnapshotError, OSError, UnicodeError) as error:
            failures.append({"path": path, "status": "source_unavailable", "detail": str(error)})
    selected, seen = [], set()
    for action in sorted(actions, key=lambda a: (a["priority"], a["path"], a["start_line"])):
        key = (action["path"], action["start_line"], action["max_lines"])
        if key in seen:
            continue
        seen.add(key)
        identity = hashlib.sha256(f"{snapshot.commit}:{key}".encode()).hexdigest()[:16]
        selected.append(
            {k: v for k, v in action.items() if k != "priority"} | {"id": "source-" + identity}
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
