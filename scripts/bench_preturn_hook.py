"""Local benchmark helper for the Track A pre-turn agent context hook (`allfather hook`).

Evaluates trigger rate, median latency (ms), mean injected token estimate, and hit@5 accuracy
over either a JSONL issue dataset or a local Git repository's recent bug-fix commits.

Usage:
    python scripts/bench_preturn_hook.py --repo . --limit 15
    python scripts/bench_preturn_hook.py --repo /path/to/repo --jsonl issues.jsonl --json
"""

from __future__ import annotations

import argparse
import json
import math
import re
import statistics
import subprocess
import sys
import threading
import time
from collections import Counter
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from allfather.hooks import run_preturn_hook  # noqa: E402
from allfather.local import LocalEngine, default_assets_dir  # noqa: E402
from allfather.parsing import universal  # noqa: E402

_FIX_RE = re.compile(r"\b(fix|bug|crash|regression|incorrect|prevent|resolve)\b", re.I)
_TRIVIAL_SAMPLES = [
    {"prompt": "hi", "gold_files": [], "gold_functions": []},
    {"prompt": "/compact", "gold_files": [], "gold_functions": []},
    {"prompt": "looks good, continue", "gold_files": [], "gold_functions": []},
]


def _load_jsonl_items(path: Path, limit: int | None = None) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line:
            continue
        row = json.loads(line)
        prompt = str(row.get("prompt") or row.get("problem_statement") or row.get("query") or "")
        gold_files = [
            str(f).replace("\\", "/") for f in (row.get("gold_files") or row.get("files") or ())
        ]
        gold_funcs = [
            str(f).replace("\\", "/")
            for f in (row.get("gold_functions") or row.get("functions") or ())
        ]
        items.append({"prompt": prompt, "gold_files": gold_files, "gold_functions": gold_funcs})
        if limit is not None and len(items) >= limit:
            break
    return items


def _mine_repo_fix_items(repo: Path, limit: int = 15) -> list[dict[str, Any]]:
    """Mine recent bug-fix commit messages and changed files from `repo` for quick local eval."""
    if not (repo / ".git").exists():
        return []
    log = subprocess.run(
        ["git", "log", "--no-merges", f"-n{max(limit * 8, 80)}", "--format=%H\t%s"],
        cwd=repo,
        capture_output=True,
        check=False,
    )
    if log.returncode != 0:
        return []
    items: list[dict[str, Any]] = []
    for line in log.stdout.decode("utf-8", "replace").splitlines():
        if len(items) >= limit:
            break
        parts = line.split("\t", 1)
        if len(parts) != 2:
            continue
        sha, subject = parts
        if not _FIX_RE.search(subject):
            continue
        body = (
            subprocess.run(
                ["git", "show", "-s", "--format=%B", sha],
                cwd=repo,
                capture_output=True,
                check=False,
            )
            .stdout.decode("utf-8", "replace")
            .strip()
        )
        if len(body) < 24:
            continue
        files_out = (
            subprocess.run(
                ["git", "diff-tree", "--no-commit-id", "--name-only", "-r", sha],
                cwd=repo,
                capture_output=True,
                check=False,
            )
            .stdout.decode("utf-8", "replace")
            .splitlines()
        )
        gold_files = [
            f.replace("\\", "/")
            for f in files_out
            if f.strip()
            and not universal.is_universal_test_path(f)
            and (repo / f).is_file()
            and universal.detect_language(f, allow_tier3=False) is not None
        ]
        if not gold_files or len(gold_files) > 5:
            continue
        items.append({"prompt": body[:2000], "gold_files": gold_files, "gold_functions": []})
    return items


def evaluate_hook_prompts(
    repo: Path,
    items: list[dict[str, Any]],
    *,
    top_k: int = 5,
    max_chars: int = 2800,
    min_chars: int = 24,
    assets_dir: Path | None = None,
    use_semantic: bool = True,
    warm_engine: bool = True,
    try_daemon: bool = False,
) -> dict[str, Any]:
    """Run `run_preturn_hook` across `items` and aggregate latency, token, and hit@5 metrics."""
    latencies: list[float] = []
    injected_tokens: list[int] = []
    triggered_count = 0
    labeled_count = 0
    hit_at_5_count = 0
    sources: Counter[str] = Counter()
    injected_hits = 0

    def _run_all(eng: LocalEngine | None) -> None:
        nonlocal triggered_count, labeled_count, hit_at_5_count, injected_hits
        for item in items:
            prompt = str(item.get("prompt") or "")
            prior_threads = set(threading.enumerate())
            started = time.perf_counter()
            res = run_preturn_hook(
                prompt=prompt,
                path=repo,
                top_k=top_k,
                max_chars=max_chars,
                min_chars=min_chars,
                output_format="claude",
                assets_dir=assets_dir,
                use_semantic=use_semantic,
                no_daemon=not try_daemon,
                engine=eng,
            )
            latencies.append((time.perf_counter() - started) * 1000)
            sources[res["source"]] += 1
            if res["source"] == "timeout":
                # Exclude cleanup from the user-visible deadline. Otherwise a
                # previous sample can occupy a worker slot or keep SQLite open.
                for thread in threading.enumerate():
                    if thread.name == "allfather-hook" and thread not in prior_threads:
                        thread.join(timeout=60)
                        if thread.is_alive():
                            raise TimeoutError("Timed-out lookup still running after 60 seconds")
            if res["triggered"]:
                triggered_count += 1
                injected_tokens.append(max(1, (len(res["context"]) + 3) // 4))

            gold_files = set(item.get("gold_files") or ())
            gold_funcs = set(item.get("gold_functions") or ())
            if gold_files or gold_funcs:
                labeled_count += 1
                hits = ((res.get("result") or {}).get("hits") or ())[:5]
                hit_ids = {str(h.get("id") or "") for h in hits}
                hit_paths = {str(h.get("path") or "") for h in hits}
                matched = bool(
                    (gold_funcs and (hit_ids & gold_funcs))
                    or (gold_files and (hit_paths & gold_files))
                )
                if matched:
                    hit_at_5_count += 1
                    # A retrieved hit can be truncated out of the injected context.
                    if any(f"{path}:" in res["context"] for path in gold_files & hit_paths):
                        injected_hits += 1

    if warm_engine:
        with LocalEngine(
            root=repo,
            assets_dir=assets_dir or default_assets_dir(),
            use_semantic=use_semantic,
        ) as eng:
            eng.sync()
            _run_all(eng)
    else:
        _run_all(None)

    n = len(items)
    median_ms = round(statistics.median(latencies), 2) if latencies else 0.0
    mean_tokens = round(statistics.mean(injected_tokens), 1) if injected_tokens else 0.0
    trigger_rate = round(triggered_count / n, 4) if n else 0.0
    hit_at_5 = round(hit_at_5_count / labeled_count, 4) if labeled_count else None
    latencies.sort()

    def percentile(p: float) -> float:
        return round(latencies[math.ceil(p * n) - 1], 2) if n else 0.0

    return {
        "repo": str(repo.resolve()),
        "total_prompts": n,
        "triggered": triggered_count,
        "trigger_rate": trigger_rate,
        "median_latency_ms": median_ms,
        "p95_latency_ms": percentile(0.95),
        "p99_latency_ms": percentile(0.99),
        "mode": "daemon-first" if try_daemon else "warm" if warm_engine else "new-engine",
        "sources": dict(sources),
        "injected_file_hits": injected_hits,
        "file_hits_per_1k_tokens": round(1000 * injected_hits / sum(injected_tokens), 4)
        if injected_tokens
        else None,
        "mean_injected_tokens": mean_tokens,
        "labeled_prompts": labeled_count,
        "hit@5": hit_at_5,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Benchmark Allfather Track A pre-turn context hook"
    )
    parser.add_argument("--repo", "--path", dest="repo", type=Path, default=Path("."))
    parser.add_argument("--jsonl", type=Path, help="optional JSONL file of prompts & gold targets")
    parser.add_argument("--limit", type=int, default=15, help="max prompts to evaluate")
    parser.add_argument("--top-k", type=int, default=5)
    parser.add_argument("--max-chars", type=int, default=2800)
    parser.add_argument("--min-chars", type=int, default=24)
    parser.add_argument("--no-semantic", action="store_true")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--cold", action="store_true", help="open a new LocalEngine per prompt")
    modes.add_argument(
        "--daemon", action="store_true", help="try the running daemon with local fallback"
    )
    parser.add_argument(
        "--include-trivial", action="store_true", help="append 3 trivial chat turns"
    )
    parser.add_argument("--assets", type=Path)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    if args.daemon and (args.assets or args.no_semantic):
        parser.error("--daemon requires default assets and semantic retrieval")

    if args.jsonl:
        items = _load_jsonl_items(args.jsonl, limit=args.limit)
    else:
        items = _mine_repo_fix_items(args.repo, limit=args.limit)
        if not items:
            items = [
                {
                    "prompt": "Investigate why authentication header stripping fails during redirect retries",
                    "gold_files": [],
                    "gold_functions": [],
                },
                *_TRIVIAL_SAMPLES,
            ]
        elif args.include_trivial:
            items = [*items, *_TRIVIAL_SAMPLES]
    if args.jsonl and args.include_trivial:
        items = [*items, *_TRIVIAL_SAMPLES]

    report = evaluate_hook_prompts(
        args.repo,
        items,
        top_k=args.top_k,
        max_chars=args.max_chars,
        min_chars=args.min_chars,
        assets_dir=args.assets,
        use_semantic=not args.no_semantic,
        warm_engine=not (args.cold or args.daemon),
        try_daemon=args.daemon,
    )
    if args.json:
        print(json.dumps(report, indent=2))
        return 0

    hit5_str = (
        f"{report['hit@5'] * 100:.1f}% ({report['labeled_prompts']} labeled)"
        if report["hit@5"] is not None
        else "n/a"
    )
    print(f"Pre-turn hook benchmark ({report['repo']}):")
    print(f"  prompts:              {report['total_prompts']}")
    print(
        f"  trigger rate:         {report['trigger_rate'] * 100:.1f}% ({report['triggered']}/{report['total_prompts']})"
    )
    print(f"  median latency:       {report['median_latency_ms']:.2f} ms")
    print(
        f"  p95 / p99 latency:    {report['p95_latency_ms']:.2f} / {report['p99_latency_ms']:.2f} ms"
    )
    print(f"  sources:              {report['sources']}")
    print(f"  mean injected tokens: {report['mean_injected_tokens']:.1f}")
    print(f"  hit@5 accuracy:       {hit5_str}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
