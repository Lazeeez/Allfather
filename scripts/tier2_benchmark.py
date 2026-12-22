"""Tier-2 Universal Language Empirical Benchmark & Confidence Calibration (C++, C#, Ruby, PHP, Kotlin).

Mines real merged bug-fix commits directly from public Git repositories in compute-node `$TMPDIR`,
maps gold patches onto Tier-2 universal symbols at `base_commit`, evaluates `LocalEngine`
(universal Tier-2 parser + BM25 + static embeddings + LambdaMART), and fits Platt logistic
calibration coefficients per language + overall Tier-2.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import shutil
import subprocess
import sys
import time
from collections import defaultdict
from pathlib import Path
from typing import Any

import numpy as np
import unidiff

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from allfather.eval.metrics import QueryScore, aggregate, score  # noqa: E402
from allfather.local import LocalEngine, default_assets_dir, default_reranker_adapter  # noqa: E402
from allfather.parsing import tier2_ast, universal  # noqa: E402

DEFAULT_TIER2_REPOS: dict[str, tuple[str, ...]] = {
    "cpp": ("fmtlib/fmt", "nlohmann/json"),
    "csharp": ("AutoMapper/AutoMapper", "Humanizr/Humanizer"),
    "ruby": ("sinatra/sinatra", "rubocop/rubocop"),
    "php": ("guzzle/guzzle", "symfony/console"),
    "kotlin": ("square/okio", "Kotlin/kotlinx.serialization"),
}

_FIX_SUBJECT = re.compile(r"\b(fix|bug|crash|regression|incorrect|prevent|resolve)\b", re.I)


def _git(cwd: Path, *args: str, timeout: float = 120.0) -> bytes | None:
    proc = subprocess.run(
        ["git", *args], cwd=cwd, capture_output=True, check=False, timeout=timeout
    )
    return proc.stdout if proc.returncode == 0 else None


def _gold_symbols_from_diff(
    repo_dir: Path, base_sha: str, fix_sha: str, target_lang: str
) -> tuple[list[str], list[str]]:
    raw = _git(repo_dir, "diff", "--unified=0", "--no-color", f"{base_sha}..{fix_sha}")
    if not raw:
        return [], []
    try:
        patch = unidiff.PatchSet.from_string(raw.decode("utf-8", "replace"))
    except Exception:
        return [], []
    gold_files: list[str] = []
    gold_funcs: list[str] = []
    for pf in patch:
        if pf.is_added_file or pf.is_removed_file:
            continue
        rel = (pf.path or "").replace("\\", "/")
        if not rel or universal.is_universal_test_path(rel):
            continue
        det = universal.detect_language(rel, allow_tier3=False)
        if det != target_lang and not (
            target_lang == "cpp" and det == "c" and rel.lower().endswith(".h")
        ):
            continue
        base_blob = _git(repo_dir, "show", f"{base_sha}:{rel}", timeout=30.0)
        if not base_blob or b"\0" in base_blob:
            continue
        syms = universal.extract_universal_symbols(base_blob, rel, target_lang)
        touched = set()
        for hunk in pf:
            for ln in hunk:
                if (ln.is_removed or ln.is_added) and ln.source_line_no is not None:
                    touched.add(ln.source_line_no)
        matched = [
            f"{rel}::{s.qualname}"
            for s in syms
            if any(s.start_line <= t <= s.end_line for t in touched)
        ]
        if matched:
            gold_files.append(rel)
            gold_funcs.extend(matched)
    return list(dict.fromkeys(gold_files)), list(dict.fromkeys(gold_funcs))


def mine_tier2_bugs(
    work_dir: Path,
    *,
    per_repo: int = 12,
    languages: list[str] | None = None,
) -> list[dict[str, Any]]:
    chosen = languages or list(DEFAULT_TIER2_REPOS)
    bugs: list[dict[str, Any]] = []
    clones_dir = work_dir / "tier2-clones"
    clones_dir.mkdir(parents=True, exist_ok=True)
    for lang in chosen:
        for repo in DEFAULT_TIER2_REPOS.get(lang, ()):
            slug = repo.replace("/", "__")
            clone_dir = clones_dir / slug
            if not clone_dir.exists():
                proc = subprocess.run(
                    [
                        "git",
                        "clone",
                        "--filter=blob:none",
                        "--depth=250",
                        f"https://github.com/{repo}.git",
                        str(clone_dir),
                    ],
                    capture_output=True,
                    check=False,
                    timeout=180,
                )
                if proc.returncode != 0:
                    continue
            log = _git(clone_dir, "log", "-n200", "--no-merges", "--format=%H%x1f%P%x1f%B%x00")
            if not log:
                continue
            found_for_repo = 0
            for entry in log.decode("utf-8", "replace").split("\0"):
                if found_for_repo >= per_repo or "\x1f" not in entry:
                    continue
                parts = entry.strip().split("\x1f", 2)
                if len(parts) < 3:
                    continue
                fix_sha, parents, body = parts[0], parts[1].strip().split(), parts[2].strip()
                if (
                    len(parents) != 1
                    or len(body) < 40
                    or not _FIX_SUBJECT.search(body.splitlines()[0])
                ):
                    continue
                base_sha = parents[0]
                gfiles, gfuncs = _gold_symbols_from_diff(clone_dir, base_sha, fix_sha, lang)
                if not gfuncs or len(gfiles) > 5 or len(gfuncs) > 10:
                    continue
                bugs.append(
                    {
                        "id": f"{repo}@{fix_sha[:10]}",
                        "repo": repo,
                        "language": lang,
                        "base_commit": base_sha,
                        "fix_commit": fix_sha,
                        "text": body[:3000],
                        "gold_files": gfiles,
                        "gold_functions": gfuncs,
                    }
                )
                found_for_repo += 1
    return bugs


def fit_platt_calibration(probs: list[float], labels: list[int]) -> dict[str, float]:
    """Fit 1D logistic calibration `sigmoid(a * logit(p) + b)` via Newton/GD + ECE check."""
    if len(probs) < 10 or len(set(labels)) < 2:
        return {"a": 1.0, "b": 0.0, "n": len(probs)}
    x = np.array(
        [math.log(max(1e-4, min(1 - 1e-4, p)) / (1 - max(1e-4, min(1 - 1e-4, p)))) for p in probs]
    )
    y = np.array(labels, dtype=np.float64)
    a, b = 1.0, 0.0
    lr = 0.05
    for _ in range(400):
        z = np.clip(a * x + b, -20.0, 20.0)
        q = 1.0 / (1.0 + np.exp(-z))
        err = q - y
        a -= lr * float((err * x).mean() + 1e-3 * (a - 1.0))
        b -= lr * float(err.mean() + 1e-3 * b)
    cal_q = 1.0 / (1.0 + np.exp(-np.clip(a * x + b, -20.0, 20.0)))
    raw_brier = float(np.mean((np.array(probs) - y) ** 2))
    cal_brier = float(np.mean((cal_q - y) ** 2))
    return {
        "a": round(float(a), 4),
        "b": round(float(b), 4),
        "n": len(probs),
        "raw_brier": round(raw_brier, 4),
        "calibrated_brier": round(cal_brier, 4),
    }


def evaluate_tier2(
    bugs: list[dict[str, Any]],
    work_dir: Path,
    out_dir: Path,
    *,
    rerank: bool = False,
    rerank_adapter: Path | None = None,
    rerank_depth: int = 80,
    use_dense: bool = False,
    cluster: bool = False,
    boost_history: bool = False,
) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    clones_dir = work_dir / "tier2-clones"
    assets = default_assets_dir()
    ks = (1, 5, 10)
    fn_scores_all: list[QueryScore] = []
    file_scores_all: list[QueryScore] = []
    by_lang: dict[str, list[QueryScore]] = defaultdict(list)
    by_lang_file: dict[str, list[QueryScore]] = defaultdict(list)
    cal_probs: list[float] = []
    cal_labels: list[int] = []
    pred_path = out_dir / "tier2_predictions.jsonl"

    dense_enc = None
    dense_cache: dict[bytes, np.ndarray] = {}
    if use_dense:
        from allfather.search.dense import SentenceEncoder

        dense_enc = SentenceEncoder()
    shared_ce = None
    if rerank or rerank_adapter is not None:
        from allfather.rank.cross_encoder import CrossEncoder

        shared_ce = CrossEncoder(adapter=rerank_adapter)

    with pred_path.open("w", encoding="utf-8") as fh:
        for bug in bugs:
            repo = str(bug["repo"])
            slug = repo.replace("/", "__")
            clone_dir = clones_dir / slug
            if not clone_dir.exists():
                proc = subprocess.run(
                    [
                        "git",
                        "clone",
                        "--filter=blob:none",
                        "--depth=250",
                        f"https://github.com/{repo}.git",
                        str(clone_dir),
                    ],
                    capture_output=True,
                    check=False,
                    timeout=180,
                )
                if proc.returncode != 0:
                    continue
            if _git(clone_dir, "checkout", "-q", "--force", str(bug["base_commit"])) is None:
                continue
            eng = LocalEngine(
                clone_dir,
                assets_dir=assets,
                persist_cache=False,
                rerank_adapter=rerank_adapter,
                rerank_depth=rerank_depth,
                dense_encoder=dense_enc,
                dense_cache=dense_cache,
            )
            if shared_ce is not None:
                eng._ce = shared_ce
                eng._ce_loaded = True
                if eng.rerank_adapter is None:
                    eng.rerank_adapter = Path("base-qwen3-reranker")
            loc = eng.locate(
                str(bug["text"]),
                top_k_results=10,
                cluster=cluster,
                boost_history=boost_history,
            )
            ranked_fns = [h.id for h in loc.hits[:10]]
            ranked_files = [f.path for f in loc.files[:10]]
            bid = str(bug["id"])
            fn_sc = score(ranked_fns, set(bug["gold_functions"]), ks)
            fl_sc = score(ranked_files, set(bug["gold_files"]), ks)
            fn_scores_all.append(fn_sc)
            file_scores_all.append(fl_sc)
            by_lang[str(bug["language"])].append(fn_sc)
            by_lang_file[str(bug["language"])].append(fl_sc)
            raw_p = (
                loc.diagnostics.raw_confidence
                if loc.diagnostics.raw_confidence is not None
                else loc.diagnostics.confidence
            )
            if raw_p is not None:
                cal_probs.append(float(raw_p))
                cal_labels.append(1 if fn_sc.hit[10] > 0 else 0)
            fh.write(
                json.dumps(
                    {
                        "id": bid,
                        "language": bug["language"],
                        "confidence": loc.diagnostics.confidence,
                        "confidence_calibrated": loc.diagnostics.confidence_calibrated,
                        "fn_hit@1": fn_sc.hit[1],
                        "fn_hit@10": fn_sc.hit[10],
                        "file_hit@10": fl_sc.hit[10],
                        "top5": ranked_fns[:5],
                    }
                )
                + "\n"
            )

    summary = {
        "n": len(fn_scores_all),
        "tier2_ast_grammars": tier2_ast.installed_tier2_grammars(),
        "dense_model": getattr(dense_enc, "name", None),
        "rerank_enabled": shared_ce is not None,
        "rerank_adapter": str(rerank_adapter)
        if rerank_adapter
        else ("base" if shared_ce else None),
        "cluster": cluster,
        "boost_history": boost_history,
        "overall_function": aggregate(fn_scores_all, ks) if fn_scores_all else {},
        "overall_file": aggregate(file_scores_all, ks) if file_scores_all else {},
        "by_language": {lang: aggregate(sc, ks) for lang, sc in sorted(by_lang.items()) if sc},
        "by_language_file": {
            lang: aggregate(sc, ks) for lang, sc in sorted(by_lang_file.items()) if sc
        },
        "tier2_calibration": fit_platt_calibration(cal_probs, cal_labels),
    }
    (out_dir / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    (out_dir / "tier2_calibration.json").write_text(
        json.dumps(summary["tier2_calibration"], indent=2) + "\n", encoding="utf-8"
    )
    return summary


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--manifest", type=Path, help="Optional pre-mined JSONL manifest")
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument(
        "--work-dir", type=Path, default=Path(os.environ.get("TMPDIR", "/tmp")) / "allfather-tier2"
    )
    ap.add_argument("--per-repo", type=int, default=12)
    ap.add_argument("--languages", nargs="+", choices=list(DEFAULT_TIER2_REPOS))
    ap.add_argument("--rerank", action="store_true", help="Enable Stage-3 Qwen3 LoRA cross-encoder")
    ap.add_argument("--rerank-adapter", type=Path, help="Explicit LoRA adapter path")
    ap.add_argument("--rerank-depth", type=int, default=80)
    ap.add_argument(
        "--dense",
        action="store_true",
        help="Enable full-repo contextual dense Stage-1 retrieval (jina-code-embeddings-0.5b)",
    )
    ap.add_argument(
        "--cluster", action="store_true", help="Enable pre-rerank call/import cluster expansion"
    )
    ap.add_argument(
        "--boost-history", action="store_true", help="Enable historical fix-commit prior"
    )
    args = ap.parse_args()

    t0 = time.perf_counter()
    if args.manifest and args.manifest.is_file():
        bugs = [
            json.loads(ln)
            for ln in args.manifest.read_text(encoding="utf-8").splitlines()
            if ln.strip()
        ]
    else:
        bugs = mine_tier2_bugs(args.work_dir, per_repo=args.per_repo, languages=args.languages)
        args.out.mkdir(parents=True, exist_ok=True)
        (args.out / "mined_tier2.jsonl").write_text(
            "\n".join(json.dumps(b) for b in bugs) + ("\n" if bugs else ""),
            encoding="utf-8",
        )
    adapter = args.rerank_adapter or (default_reranker_adapter() if args.rerank else None)
    summary = evaluate_tier2(
        bugs,
        args.work_dir,
        args.out,
        rerank=args.rerank,
        rerank_adapter=adapter,
        rerank_depth=args.rerank_depth,
        use_dense=args.dense,
        cluster=args.cluster,
        boost_history=args.boost_history,
    )
    summary["elapsed_s"] = round(time.perf_counter() - t0, 1)
    (args.out / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2))
    shutil.rmtree(args.work_dir / "tier2-clones", ignore_errors=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
