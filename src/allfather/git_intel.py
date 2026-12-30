"""Local Git intelligence: temporal co-change graph, churn, commit search, and diff parsing.

Works across all supported languages directly on any local Git working tree with zero
external dependencies beyond `git` and `unidiff`. Results are cached per `HEAD` OID so
repeated queries in a warm CLI or MCP session incur zero subprocess overhead.
"""

from __future__ import annotations

import math
import re
import subprocess
import threading
import time
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import unidiff

from allfather.parsing import universal
from allfather.search.bm25 import BM25Index, Vocab, top_k
from allfather.search.tokenize import code_counts

_FIX_RE = re.compile(r"\b(fix(e[sd])?|bug|regression|crash|error|incorrect|wrong|revert)\b", re.I)
_MAX_COMMIT_FILES = 40
_DAY = 86_400.0


@dataclass(frozen=True, slots=True)
class CommitRecord:
    sha: str
    timestamp: int
    author: str
    subject: str
    files: tuple[str, ...]
    is_fix: bool


@dataclass(frozen=True, slots=True)
class CoChangePartner:
    path: str
    score: float
    shared_commits: int
    confidence: float
    is_test: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "score": round(self.score, 4),
            "shared_commits": self.shared_commits,
            "confidence": round(self.confidence, 3),
            "is_test": self.is_test,
        }


@dataclass(frozen=True, slots=True)
class ChangedFile:
    path: str
    status: str
    added_lines: tuple[int, ...]
    removed_lines: tuple[int, ...]

    @property
    def touched_lines(self) -> tuple[int, ...]:
        return tuple(sorted(set(self.added_lines) | set(self.removed_lines)))


def _run_git(root: Path, args: list[str], timeout: float = 15.0) -> bytes | None:
    try:
        proc = subprocess.run(
            ["git", *args],
            cwd=root,
            capture_output=True,
            check=False,
            timeout=timeout,
        )
        if proc.returncode != 0:
            return None
        return proc.stdout
    except (OSError, subprocess.SubprocessError):
        return None


def _stem(path: str) -> str:
    name = path.rsplit("/", 1)[-1]
    base = name.rsplit(".", 1)[0] if "." in name else name
    for suffix in (".test", ".spec", ".tests", ".specs", "_test", "Test", "Tests", "IT"):
        if base.endswith(suffix) and len(base) > len(suffix):
            base = base[: -len(suffix)]
    if base.startswith("test_") and len(base) > 5:
        base = base[5:]
    return base.lower()


class LocalGitIntel:
    """Cached multi-language Git history, temporal co-change graph, and diff analyzer."""

    def __init__(self, root: Path, *, max_commits: int = 2000) -> None:
        self.root = root.resolve()
        self.max_commits = max_commits
        self._lock = threading.RLock()
        self._head: str | None = None
        self._commits: list[CommitRecord] = []
        self._file_commits: dict[str, list[int]] = {}
        self._vocab: Vocab | None = None
        self._msg_index: BM25Index | None = None
        self._loaded = False

    def head_oid(self) -> str | None:
        if not (self.root / ".git").exists():
            return None
        out = _run_git(self.root, ["rev-parse", "--verify", "HEAD"], timeout=5.0)
        return out.decode("utf-8", "replace").strip() if out else None

    def _validate_ref(self, ref: str) -> str:
        """Validate a user-supplied git ref or range to prevent option injection."""
        if not ref or len(ref) > 256:
            raise ValueError("invalid git ref")
        if ref.startswith("-"):
            raise ValueError(f"invalid git ref: {ref!r}")
        if any(ord(c) <= 0x20 or ord(c) == 0x7F for c in ref):
            raise ValueError(f"invalid git ref: {ref!r}")
        if "..." in ref:
            left, right = ref.split("...", 1)
            if ".." in left or ".." in right or (not left and not right):
                raise ValueError(f"invalid git ref range: {ref!r}")
            parts = [p for p in (left, right) if p]
        elif ".." in ref:
            left, right = ref.split("..", 1)
            if ".." in left or ".." in right or (not left and not right):
                raise ValueError(f"invalid git ref range: {ref!r}")
            parts = [p for p in (left, right) if p]
        else:
            parts = [ref]
        for part in parts:
            if part.startswith("-"):
                raise ValueError(f"invalid git ref: {ref!r}")
            if (
                _run_git(
                    self.root,
                    ["rev-parse", "--verify", "--quiet", f"{part}^{{commit}}"],
                    timeout=5.0,
                )
                is None
            ):
                raise ValueError(f"unknown git ref: {part!r}")
        return ref

    def _ensure_loaded(self) -> bool:
        with self._lock:
            head = self.head_oid()
            if head is None:
                self._loaded = True
                self._head = None
                self._commits = []
                self._file_commits = {}
                self._vocab = None
                self._msg_index = None
                return False
            if self._loaded and self._head == head:
                return bool(self._commits)

            raw = _run_git(
                self.root,
                [
                    "log",
                    f"-n{self.max_commits}",
                    "--no-renames",
                    "--name-only",
                    "--format=%x00%H%x1f%ct%x1f%an%x1f%s%x01",
                ],
                timeout=20.0,
            )
            commits: list[CommitRecord] = []
            file_commits: dict[str, list[int]] = defaultdict(list)
            if raw:
                text = raw.decode("utf-8", "replace")
                for rec in text.split("\0")[1:]:
                    meta_part, _, files_part = rec.partition("\x01")
                    fields = meta_part.strip().split("\x1f")
                    if len(fields) < 4:
                        continue
                    sha, ts_str, author, subject = fields[0], fields[1], fields[2], fields[3]
                    try:
                        ts = int(ts_str)
                    except ValueError:
                        ts = 0
                    files = tuple(
                        dict.fromkeys(
                            line.strip().replace("\\", "/")
                            for line in files_part.splitlines()
                            if line.strip() and universal.detect_language(line.strip()) is not None
                        )
                    )
                    if not files:
                        continue
                    idx = len(commits)
                    commits.append(
                        CommitRecord(
                            sha=sha,
                            timestamp=ts,
                            author=author,
                            subject=subject,
                            files=files,
                            is_fix=bool(_FIX_RE.search(subject)),
                        )
                    )
                    for f in files:
                        file_commits[f].append(idx)

            if commits:
                vocab = Vocab()
                docs = [vocab.vectorize(code_counts(c.subject)) for c in commits]
                msg_index: BM25Index | None = BM25Index.from_docs(docs, len(vocab))
            else:
                vocab = None
                msg_index = None

            self._head = head
            self._commits = commits
            self._file_commits = dict(file_commits)
            self._vocab = vocab
            self._msg_index = msg_index
            self._loaded = True
            return bool(commits)

    def co_changes(
        self,
        path: str,
        *,
        limit: int = 8,
        include_tests: bool = True,
        existing_paths: set[str] | None = None,
    ) -> list[CoChangePartner]:
        """Files that frequently change in the same commits as `path`."""
        with self._lock:
            if not self._ensure_loaded():
                return []
            commits = self._commits
            file_commits = self._file_commits
        norm = path.replace("\\", "/")
        c_idxs = file_commits.get(norm)
        if not c_idxs:
            return []
        now = commits[0].timestamp if commits else int(time.time())
        scores: dict[str, float] = defaultdict(float)
        shared: dict[str, int] = defaultdict(int)
        denom = 0
        for ci in c_idxs:
            c = commits[ci]
            n_files = len(c.files)
            if n_files < 2 or n_files > _MAX_COMMIT_FILES:
                continue
            denom += 1
            age_days = max(0.0, (now - c.timestamp) / _DAY)
            weight = math.exp(-age_days / 180.0) / math.sqrt(n_files - 1)
            if c.is_fix:
                weight *= 1.25
            for other in c.files:
                if other == norm:
                    continue
                if existing_paths is not None and other not in existing_paths:
                    continue
                if not include_tests and universal.is_universal_test_path(other):
                    continue
                scores[other] += weight
                shared[other] += 1
        if not scores or denom == 0:
            return []
        partners = [
            CoChangePartner(
                path=other,
                score=sc,
                shared_commits=shared[other],
                confidence=shared[other] / denom,
                is_test=universal.is_universal_test_path(other),
            )
            for other, sc in scores.items()
        ]
        partners.sort(key=lambda p: (-p.score, -p.shared_commits, p.path))
        return partners[:limit]

    def related_tests(
        self,
        paths: Sequence[str],
        all_repo_paths: Sequence[str],
        *,
        limit: int = 8,
    ) -> list[dict[str, Any]]:
        """Rank test files most likely to exercise `paths` via co-change + naming heuristics."""
        all_tests = [p for p in all_repo_paths if universal.is_universal_test_path(p)]
        if not all_tests or not paths:
            return []
        test_set = set(all_tests)
        scores: dict[str, float] = defaultdict(float)
        reasons: dict[str, set[str]] = defaultdict(set)

        for src in paths:
            src_norm = src.replace("\\", "/")
            if universal.is_universal_test_path(src_norm):
                continue
            src_stem = _stem(src_norm)
            src_dir = src_norm.rsplit("/", 1)[0] if "/" in src_norm else ""
            src_lang = universal.detect_language(src_norm)
            for partner in self.co_changes(
                src_norm, limit=12, include_tests=True, existing_paths=test_set
            ):
                if partner.is_test:
                    scores[partner.path] += 2.0 + partner.score * 2.0
                    reasons[partner.path].add(
                        f"co-changed {partner.shared_commits}x with {src_norm}"
                    )

            for tp in all_tests:
                if src_lang and universal.detect_language(tp) != src_lang:
                    continue
                tp_stem = _stem(tp)
                if not src_stem or len(src_stem) < 2:
                    continue
                if tp_stem == src_stem:
                    bonus = 3.0 if (src_dir and tp.startswith(src_dir + "/")) else 2.2
                    scores[tp] += bonus
                    reasons[tp].add(f"matching test name for {src_norm}")
                elif src_stem in tp_stem and len(src_stem) >= 4:
                    scores[tp] += 1.0
                    reasons[tp].add(f"name overlap with {src_norm}")

        ranked = sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))[:limit]
        return [
            {
                "path": tp,
                "score": round(sc, 3),
                "reasons": sorted(reasons[tp])[:3],
            }
            for tp, sc in ranked
        ]

    def file_summary(self, path: str, *, recent_limit: int = 5) -> dict[str, Any]:
        """Churn, fix churn, and recent commit summaries for a file."""
        with self._lock:
            if not self._ensure_loaded():
                return {"churn_90d": 0, "churn_365d": 0, "fix_churn_365d": 0, "recent_commits": []}
            commits = self._commits
            file_commits = self._file_commits
        norm = path.replace("\\", "/")
        c_idxs = file_commits.get(norm, [])
        if not c_idxs:
            return {"churn_90d": 0, "churn_365d": 0, "fix_churn_365d": 0, "recent_commits": []}
        now = commits[0].timestamp
        churn_90 = 0
        churn_365 = 0
        fix_365 = 0
        recent: list[dict[str, Any]] = []
        for ci in c_idxs:
            c = commits[ci]
            age_days = max(0.0, (now - c.timestamp) / _DAY)
            if age_days <= 90.0:
                churn_90 += 1
            if age_days <= 365.0:
                churn_365 += 1
                if c.is_fix:
                    fix_365 += 1
            if len(recent) < recent_limit:
                recent.append(
                    {
                        "sha": c.sha[:10],
                        "age_days": round(age_days, 1),
                        "author": c.author,
                        "subject": c.subject[:120],
                        "is_fix": c.is_fix,
                    }
                )
        return {
            "churn_90d": churn_90,
            "churn_365d": churn_365,
            "fix_churn_365d": fix_365,
            "recent_commits": recent,
        }

    def commit_similarity(self, query: str, *, top: int = 30) -> dict[str, float]:
        """Files touched by past commits whose message resembles `query`."""
        with self._lock:
            if not self._ensure_loaded() or self._msg_index is None or self._vocab is None:
                return {}
            commits = self._commits
            msg_index = self._msg_index
            vocab = self._vocab
        scores = msg_index.scores(vocab.lookup(code_counts(query)))
        out: dict[str, float] = defaultdict(float)
        for ci in top_k(scores, top):
            sc = float(scores[ci])
            if sc <= 0:
                break
            c = commits[int(ci)]
            if len(c.files) > _MAX_COMMIT_FILES:
                continue
            w = sc / math.sqrt(len(c.files))
            for f in c.files:
                out[f] += w
        return dict(out)

    def similar_commits(self, query: str, *, limit: int = 5) -> list[dict[str, Any]]:
        """Past commits (prioritizing bug fixes) whose message matches `query`."""
        with self._lock:
            if not self._ensure_loaded() or self._msg_index is None or self._vocab is None:
                return []
            commits = self._commits
            msg_index = self._msg_index
            vocab = self._vocab
        scores = msg_index.scores(vocab.lookup(code_counts(query)))
        now = commits[0].timestamp if commits else int(time.time())
        ranked: list[tuple[float, CommitRecord]] = []
        for ci in top_k(scores, max(limit * 4, 20)):
            sc = float(scores[ci])
            if sc <= 0:
                break
            c = commits[int(ci)]
            if len(c.files) > _MAX_COMMIT_FILES:
                continue
            boosted = sc * (1.25 if c.is_fix else 1.0)
            ranked.append((boosted, c))
        ranked.sort(key=lambda item: (-item[0], -item[1].timestamp))
        return [
            {
                "sha": c.sha[:10],
                "subject": c.subject[:140],
                "author": c.author,
                "age_days": round(max(0.0, (now - c.timestamp) / _DAY), 1),
                "is_fix": c.is_fix,
                "score": round(sc, 3),
                "files": list(c.files[:6]),
            }
            for sc, c in ranked[:limit]
        ]

    def working_diff(self, ref: str | None = None) -> list[ChangedFile]:
        """Parse local uncommitted changes (or `git diff <ref>`) into file/line edits."""
        if not (self.root / ".git").exists():
            return []
        args = ["diff", "--unified=0", "--no-color"]
        if ref:
            args.append(self._validate_ref(ref))
        else:
            head = self.head_oid()
            if head is not None:
                args.append("HEAD")
        args.append("--")
        raw = _run_git(self.root, args, timeout=15.0)
        if not raw:
            return []
        try:
            patch = unidiff.PatchSet.from_string(raw.decode("utf-8", "replace"))
        except Exception:
            return []
        changed: list[ChangedFile] = []
        for pf in patch:
            path = (pf.path or "").replace("\\", "/")
            if not path or universal.detect_language(path) is None:
                continue
            status = (
                "added" if pf.is_added_file else "removed" if pf.is_removed_file else "modified"
            )
            added: list[int] = []
            removed: list[int] = []
            for hunk in pf:
                for line in hunk:
                    if line.is_added and line.target_line_no is not None:
                        added.append(line.target_line_no)
                    elif line.is_removed and line.source_line_no is not None:
                        removed.append(line.source_line_no)
            changed.append(
                ChangedFile(
                    path=path,
                    status=status,
                    added_lines=tuple(added),
                    removed_lines=tuple(removed),
                )
            )
        return changed
