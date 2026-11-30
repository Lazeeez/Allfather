"""Read pinned, cached Git objects without checkout, hooks, filters or lazy fetching."""

from __future__ import annotations

import hashlib
import os
import re
from pathlib import Path, PurePosixPath

from allfather.diagnosis.execution import capture

SHA = re.compile(r"[0-9a-f]{40}\Z")
REPO = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+\Z")


class SnapshotError(ValueError):
    pass


def safe_path(value: str) -> str:
    path = PurePosixPath(value)
    if (
        not value
        or path.is_absolute()
        or path.as_posix() != value
        or any(p in {".", ".."} or p.lower() == ".git" for p in path.parts)
        or any(c in value for c in '\\:\x00\r\n<>"|?*')
        or any(
            p.endswith((".", " "))
            or p.split(".")[0].upper()
            in {
                "CON",
                "PRN",
                "AUX",
                "NUL",
                *(f"COM{i}" for i in range(1, 10)),
                *(f"LPT{i}" for i in range(1, 10)),
            }
            for p in path.parts
        )
    ):
        raise SnapshotError("unsafe repository path")
    return value


class Snapshot:
    def __init__(self, mirror: Path, commit: str, *, max_file_bytes: int = 2_000_000):
        if not SHA.fullmatch(commit):
            raise SnapshotError("snapshot requires a full lowercase commit SHA")
        if max_file_bytes < 1:
            raise SnapshotError("invalid file bound")
        self.mirror, self.commit, self.max_file_bytes = mirror.resolve(), commit, max_file_bytes
        if not self.mirror.is_dir():
            raise SnapshotError("cached repository mirror is unavailable; no automatic fetch")
        resolved = self.git(["rev-parse", "--verify", f"{commit}^{{commit}}"], 256).decode().strip()
        if resolved != commit:
            raise SnapshotError("snapshot identity mismatch")
        self.tree = self.git(["rev-parse", f"{commit}^{{tree}}"], 256).decode().strip()
        self.entries = {}
        inventory = self.git(["ls-tree", "-r", "-z", commit], 8_000_000)
        for record in inventory.split(b"\0"):
            if not record:
                continue
            metadata, raw_path = record.split(b"\t", 1)
            mode, kind, oid = metadata.decode("ascii").split()
            path = raw_path.decode("utf-8", errors="strict")
            self.entries[path] = {"mode": mode, "kind": kind, "oid": oid}

    def git(self, args: list[str], limit: int) -> bytes:
        # Use a bounded read for stdout; size checks precede reading blob contents.
        env = {
            **os.environ,
            "GIT_NO_LAZY_FETCH": "1",
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_OPTIONAL_LOCKS": "0",
        }
        result = capture(
            ["git", "--no-replace-objects", "-C", str(self.mirror), *args],
            env=env,
            seconds=30,
            max_bytes=limit,
            binary=True,
            merge_stderr=False,
        )
        if result["status"] != "ok":
            raise SnapshotError(
                f"cached Git {args[0]} failed ({result['status']}); no automatic fetch"
            )
        return result["output"]

    def read(self, path: str) -> bytes:
        safe_path(path)
        entry = self.entries.get(path)
        if entry is None:
            raise SnapshotError("file is absent from the pinned snapshot")
        if entry["kind"] != "blob" or entry["mode"] not in {"100644", "100755"}:
            raise SnapshotError("symlinks and submodules are not materialized")
        size = int(self.git(["cat-file", "-s", entry["oid"]], 256))
        if size > self.max_file_bytes:
            raise SnapshotError("file exceeds snapshot limit")
        return self.git(["cat-file", "blob", entry["oid"]], self.max_file_bytes)

    def excerpt(
        self, path: str, *, start_line: int = 1, max_lines: int = 100, max_chars: int = 8000
    ) -> dict:
        if start_line < 1 or max_lines < 1 or max_chars < 1:
            raise SnapshotError("excerpt limits must be positive")
        raw = self.read(path)
        if b"\0" in raw:
            raise SnapshotError("binary content is not a source observation")
        text = raw.decode("utf-8", errors="replace")
        lines = text.splitlines(keepends=True)
        if start_line > max(1, len(lines)):
            raise SnapshotError("requested line is outside the source file")
        visible = "".join(lines[start_line - 1 : start_line - 1 + max_lines])[:max_chars]
        return {
            "path": path,
            "blob": self.entries[path]["oid"],
            "sha256": hashlib.sha256(raw).hexdigest(),
            "bytes": len(raw),
            "text": visible,
            "start_line": start_line,
            "end_line": start_line + max(0, len(visible.splitlines()) - 1),
            "truncated": start_line > 1 or len(visible) < len(text),
        }

    def materialize(
        self, directory: Path, paths: list[str], *, max_bytes: int = 64_000_000
    ) -> dict:
        """Explicit selected-file snapshot, not an implicit complete checkout."""
        if not paths or len(paths) > 20000 or len(paths) != len(set(paths)):
            raise SnapshotError("invalid materialization file set")
        root = directory.resolve()
        root.mkdir(parents=True, exist_ok=True)
        if any(root.iterdir()):
            raise SnapshotError("snapshot destination must be empty")
        seen, total, files = set(), 0, []
        for path in sorted(paths):
            safe_path(path)
            key = path.casefold()
            if key in seen:
                raise SnapshotError("case-colliding paths cannot be materialized portably")
            seen.add(key)
            raw = self.read(path)
            total += len(raw)
            if total > max_bytes:
                raise SnapshotError("snapshot exceeds total materialization limit")
            target = root.joinpath(*PurePosixPath(path).parts)
            if not target.resolve().is_relative_to(root):
                raise SnapshotError("snapshot path escapes destination")
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open("xb") as stream:
                stream.write(raw)
            files.append(
                {"path": path, "sha256": hashlib.sha256(raw).hexdigest(), "bytes": len(raw)}
            )
        return {
            "commit": self.commit,
            "tree": self.tree,
            "scope": "explicit_selected_files",
            "files": files,
            "bytes": total,
        }
