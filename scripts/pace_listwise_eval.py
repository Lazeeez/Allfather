"""PACE Stage-4 Listwise Call-Graph Cluster Reranker evaluation on fresh-2026 (Phase 8).

Checks out each bug's `base_commit` into node-local `$TMPDIR` (never shared scratch),
runs Allfather's Stage-3 `LocalEngine.locate()` baseline, then runs `rerank_listwise()`
against a local vLLM OpenAI-compatible server over the top-10 candidate cluster + 1-hop
call graph. Writes resumable JSONL predictions and paired bootstrap deltas vs baseline.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from allfather.eval.metrics import (  # noqa: E402
    QueryScore,
    aggregate,
    metric_values,
    paired_bootstrap,
    score,
)
from allfather.local import LocalEngine, default_assets_dir  # noqa: E402
from allfather.rank.listwise import ListwiseConfig, rerank_listwise  # noqa: E402


def _checkout_base(repo: str, commit: str, work_dir: Path, mirror_dir: Path) -> Path | None:
    del work_dir  # repo_cache holds the reusable blobless checkout per repository
    slug = repo.replace("/", "__")
    repo_cache = mirror_dir / slug
    git_env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
    if not repo_cache.exists():
        repo_cache.parent.mkdir(parents=True, exist_ok=True)
        proc = subprocess.run(
            [
                "git",
                "clone",
                "--filter=blob:none",
                "--no-checkout",
                f"https://github.com/{repo}.git",
                str(repo_cache),
            ],
            capture_output=True,
            text=True,
            env=git_env,
            check=False,
            timeout=180,
        )
        if proc.returncode != 0:
            print(f"[warn] git clone failed for {repo}: {proc.stderr.strip()[:200]}", flush=True)
            shutil.rmtree(repo_cache, ignore_errors=True)
            return None
    has_commit = subprocess.run(
        ["git", "-C", str(repo_cache), "cat-file", "-e", f"{commit}^{{commit}}"],
        capture_output=True,
        env=git_env,
        check=False,
    )
    if has_commit.returncode != 0:
        fetch = subprocess.run(
            ["git", "-C", str(repo_cache), "fetch", "--depth=1", "origin", commit],
            capture_output=True,
            text=True,
            env=git_env,
            check=False,
            timeout=120,
        )
        if fetch.returncode != 0:
            print(
                f"[warn] git fetch failed for {repo}@{commit[:10]}: {fetch.stderr.strip()[:200]}",
                flush=True,
            )
            return None
    subprocess.run(
        ["git", "-C", str(repo_cache), "clean", "-fdx"],
        capture_output=True,
        env=git_env,
        check=False,
    )
    co = subprocess.run(
        ["git", "-C", str(repo_cache), "checkout", "--detach", "--force", commit],
        capture_output=True,
        text=True,
        env=git_env,
        check=False,
        timeout=180,
    )
    if co.returncode != 0:
        print(
            f"[warn] git checkout failed for {repo}@{commit[:10]}: {co.stderr.strip()[:200]}",
            flush=True,
        )
        return None
    return repo_cache


def _load_done(jsonl_path: Path) -> dict[str, dict[str, Any]]:
    done: dict[str, dict[str, Any]] = {}
    if not jsonl_path.is_file():
        return done
    for line in jsonl_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        if "id" in row:
            done[str(row["id"])] = row
    return done


def summarize_predictions(rows: list[dict[str, Any]]) -> dict[str, Any]:
    ks = (1, 5, 10)
    base_scores: list[QueryScore] = []
    lw_scores: list[QueryScore] = []
    adapt_f1s: list[float] = []
    for r in rows:
        gold = set(r.get("gold_functions") or [])
        if not gold:
            continue
        base_ranked = list(r.get("baseline_top10") or [])
        lw_ranked = list(r.get("listwise_top10") or base_ranked)
        base_scores.append(score(base_ranked, gold, ks))
        lw_scores.append(score(lw_ranked, gold, ks))
        k_rec = max(1, int(r.get("recommended_count") or 3))
        pred_set = set(lw_ranked[:k_rec])
        tp = len(pred_set & gold)
        prec = tp / len(pred_set) if pred_set else 0.0
        rec = tp / len(gold)
        adapt_f1s.append((2 * prec * rec / (prec + rec)) if (prec + rec) > 0 else 0.0)

    if not base_scores:
        return {"n": 0}
    base_agg = aggregate(base_scores, ks)
    lw_agg = aggregate(lw_scores, ks)
    deltas = {}
    for metric in ("hit@1", "hit@5", "hit@10", "all@10", "mrr"):
        a = metric_values(base_scores, metric)
        b = metric_values(lw_scores, metric)
        pb = paired_bootstrap(a, b, n=2000)
        deltas[metric] = {
            "baseline": round(float(base_agg[metric]), 4),
            "listwise": round(float(lw_agg[metric]), 4),
            "delta": round(float(pb.delta), 4),
            "ci95": [round(float(pb.ci95[0]), 4), round(float(pb.ci95[1]), 4)],
            "p_value": round(float(pb.p_value), 4),
            "wins": pb.wins,
            "losses": pb.losses,
        }
    return {
        "n": len(base_scores),
        "baseline": {k: round(v, 4) if isinstance(v, float) else v for k, v in base_agg.items()},
        "listwise": {k: round(v, 4) if isinstance(v, float) else v for k, v in lw_agg.items()},
        "adaptive_shortlist_f1": round(sum(adapt_f1s) / len(adapt_f1s), 4),
        "paired_deltas": deltas,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--gold", type=Path, default=ROOT / "data" / "fresh-full" / "gold.jsonl")
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument(
        "--work-dir",
        type=Path,
        default=Path(os.environ.get("TMPDIR", "/tmp")) / "allfather-listwise",
    )
    ap.add_argument("--model", required=True)
    ap.add_argument(
        "--base-url", default=os.environ.get("OPEN_MODEL_URL", "http://127.0.0.1:8000/v1")
    )
    ap.add_argument("--limit", type=int, default=0, help="0 means all bugs in gold JSONL")
    args = ap.parse_args()

    args.out.mkdir(parents=True, exist_ok=True)
    pred_path = args.out / "predictions.jsonl"
    done = _load_done(pred_path)

    bugs = [
        json.loads(ln) for ln in args.gold.read_text(encoding="utf-8").splitlines() if ln.strip()
    ]
    if args.limit > 0:
        bugs = bugs[: args.limit]

    base_url = args.base_url.rstrip("/")
    if not base_url.endswith("/v1"):
        base_url = base_url + "/v1"
    cfg = ListwiseConfig(
        provider="openai", model=args.model, api_key="vllm", base_url=base_url, timeout=90.0
    )

    mirror_dir = args.work_dir / "mirrors"
    checkouts_dir = args.work_dir / "checkouts"
    assets = default_assets_dir()
    t_start = time.perf_counter()

    with pred_path.open("a", encoding="utf-8") as fh:
        for idx, bug in enumerate(bugs, start=1):
            bid = str(bug["id"])
            if bid in done:
                continue
            repo = str(bug["repo"])
            commit = str(bug["base_commit"])
            text = str(bug.get("text") or bug.get("problem_statement") or "")
            co = _checkout_base(repo, commit, checkouts_dir, mirror_dir)
            if co is None:
                continue
            try:
                eng = LocalEngine(co, assets_dir=assets, persist_cache=False)
                loc = eng.locate(text, top_k_results=10, include_text=True)
                base_ids = [h.id for h in loc.hits[:10]]
                lw_input = [
                    {
                        "id": h.id,
                        "path": h.path,
                        "start_line": h.start_line,
                        "end_line": h.end_line,
                        "callers": list(h.callers),
                        "callees": list(h.callees),
                        "text": h.text or "",
                    }
                    for h in loc.hits[:10]
                ]
                t_lw = time.perf_counter()
                lw = rerank_listwise(text, lw_input, config=cfg)
                lw_ms = round((time.perf_counter() - t_lw) * 1000.0, 1)
                row = {
                    "id": bid,
                    "repo": repo,
                    "language": bug.get("language") or bug.get("project_language") or "",
                    "gold_functions": list(bug.get("gold_functions") or []),
                    "baseline_top10": base_ids,
                    "listwise_top10": list(lw.ordered_ids) if lw else base_ids,
                    "listwise_ok": lw is not None,
                    "recommended_count": lw.recommended_count if lw else 3,
                    "hypotheses": list(lw.hypotheses) if lw else [],
                    "confidence": loc.diagnostics.confidence,
                    "lw_ms": lw_ms,
                }
                fh.write(json.dumps(row) + "\n")
                fh.flush()
                done[bid] = row
                if idx % 10 == 0 or idx == len(bugs):
                    summary = summarize_predictions(list(done.values()))
                    summary["model"] = args.model
                    summary["elapsed_s"] = round(time.perf_counter() - t_start, 1)
                    (args.out / "summary.json").write_text(
                        json.dumps(summary, indent=2) + "\n", encoding="utf-8"
                    )
                    print(
                        f"[{idx}/{len(bugs)}] hit@1: {summary.get('paired_deltas', {}).get('hit@1')}",
                        flush=True,
                    )
            finally:
                shutil.rmtree(co / ".allfather", ignore_errors=True)

    final = summarize_predictions(list(done.values()))
    final["model"] = args.model
    final["elapsed_s"] = round(time.perf_counter() - t_start, 1)
    (args.out / "summary.json").write_text(json.dumps(final, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(final, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
