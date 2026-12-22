"""Fine-tune a Universal 11-Language Qwen3-Reranker LoRA adapter on PACE (Tier-1 + Tier-2).

Mines hard-negative CE training pairs (`pos` gold functions vs Stage-2 LambdaMART's top-20
wrong functions, formatted with `path::qualname\\ntext`) from Tier-2 repositories that are
STRICTLY DISJOINT from `scripts/tier2_benchmark.py` evaluation repositories (zero repo leakage),
optionally merges Tier-1 CE training records, trains a LoRA adapter via `train_cross_encoder`,
and evaluates it on the held-out Tier-2 evaluation benchmark.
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
sys.path.insert(0, str(ROOT / "scripts"))

import tier2_benchmark as t2  # noqa: E402

from allfather.local import LocalEngine, default_assets_dir  # noqa: E402
from allfather.rank.ce_train import train_cross_encoder  # noqa: E402

# Strictly disjoint from `tier2_benchmark.DEFAULT_TIER2_REPOS` to prevent any repository leakage!
TRAIN_TIER2_REPOS: dict[str, tuple[str, ...]] = {
    "cpp": ("gabime/spdlog", "CLIUtils/CLI11", "Neargye/magic_enum"),
    "csharp": ("FluentValidation/FluentValidation", "RestSharp/RestSharp", "App-vNext/Polly"),
    "ruby": ("sidekiq/sidekiq", "faker-ruby/faker"),
    "php": ("Seldaek/monolog", "briannesbitt/Carbon"),
    "kotlin": ("InsertKoinIO/koin", "arrow-kt/arrow"),
}


def mine_ce_training_records(
    work_dir: Path,
    *,
    per_repo: int = 25,
    n_neg: int = 20,
    languages: list[str] | None = None,
) -> list[dict[str, Any]]:
    clones_dir = work_dir / "train-clones"
    clones_dir.mkdir(parents=True, exist_ok=True)
    assets = default_assets_dir()
    records: list[dict[str, Any]] = []

    for lang, repos in TRAIN_TIER2_REPOS.items():
        if languages and lang not in languages:
            continue
        for repo in repos:
            slug = repo.replace("/", "__")
            clone_dir = clones_dir / slug
            if not clone_dir.exists():
                proc = subprocess.run(
                    [
                        "git",
                        "clone",
                        "--filter=blob:none",
                        "--depth=300",
                        f"https://github.com/{repo}.git",
                        str(clone_dir),
                    ],
                    capture_output=True,
                    check=False,
                    timeout=180,
                )
                if proc.returncode != 0:
                    continue
            log_out = t2._git(clone_dir, "log", "--no-merges", "-n250", "--format=%H\t%P\t%s")
            if not log_out:
                continue
            found = 0
            for ln in log_out.decode("utf-8", "replace").splitlines():
                if found >= per_repo:
                    break
                parts = ln.split("\t", 2)
                if len(parts) != 3:
                    continue
                fix_sha, parents_s, subj = parts
                parents = parents_s.split()
                if len(parents) != 1 or not t2._FIX_SUBJECT.search(subj):
                    continue
                body_b = t2._git(clone_dir, "show", "-s", "--format=%B", fix_sha, timeout=30.0)
                if not body_b:
                    continue
                body = body_b.decode("utf-8", "replace").strip()
                if len(body) < 30:
                    continue
                base_sha = parents[0]
                gfiles, gfuncs = t2._gold_symbols_from_diff(clone_dir, base_sha, fix_sha, lang)
                if not gfuncs or len(gfiles) > 5 or len(gfuncs) > 8:
                    continue
                if t2._git(clone_dir, "checkout", "-q", "--force", base_sha) is None:
                    continue
                eng = LocalEngine(clone_dir, assets_dir=assets, persist_cache=False)
                loc = eng.locate(body[:3000], top_k_results=max(n_neg + 10, 35), include_text=True)
                view, _ = eng.sync()
                gold_set = set(gfuncs)
                pos_texts: list[str] = []
                for gid in gfuncs:
                    row = view.id_to_row.get(gid)
                    if row is not None:
                        u = view.units[row]
                        pos_texts.append(f"{u.path}::{u.qualname}\n{u.text}")
                neg_texts: list[str] = []
                for h in loc.hits:
                    if h.id not in gold_set and h.text:
                        neg_texts.append(f"{h.path}::{h.qualname}\n{h.text}")
                        if len(neg_texts) >= n_neg:
                            break
                if pos_texts and len(neg_texts) >= 4:
                    records.append(
                        {
                            "qid": f"{repo}@{fix_sha[:10]}",
                            "language": lang,
                            "query": body[:3000],
                            "pos": pos_texts,
                            "neg": neg_texts,
                        }
                    )
                    found += 1
    return records


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument(
        "--work-dir",
        type=Path,
        default=Path(os.environ.get("TMPDIR", "/tmp")) / "allfather-universal-ce",
    )
    ap.add_argument("--tier1-data", type=Path, help="Optional Tier-1 CE JSONL to mix with Tier-2")
    ap.add_argument("--base", default="Qwen/Qwen3-Reranker-0.6B")
    ap.add_argument("--per-repo", type=int, default=25)
    ap.add_argument("--epochs", type=int, default=2)
    ap.add_argument("--group", type=int, default=8)
    ap.add_argument("--lr", type=float, default=1e-4)
    ap.add_argument("--skip-eval", action="store_true")
    args = ap.parse_args()

    t0 = time.perf_counter()
    args.out.mkdir(parents=True, exist_ok=True)
    tier2_records = mine_ce_training_records(args.work_dir, per_repo=args.per_repo)
    records = list(tier2_records)
    if args.tier1_data and args.tier1_data.is_file():
        t1_rows = [
            json.loads(ln)
            for ln in args.tier1_data.read_text(encoding="utf-8").splitlines()
            if ln.strip()
        ]
        # Sample balanced Tier-1 subset so Tier-2 isn't drowned out
        cap = max(len(tier2_records) * 2, 200)
        records.extend(t1_rows[:cap])

    adapter_dir = args.out / "ce_universal"
    if records:
        train_cross_encoder(
            records,
            adapter_dir,
            epochs=args.epochs,
            group=args.group,
            lr=args.lr,
            base=args.base,
        )

    summary: dict[str, Any] = {
        "base_model": args.base,
        "tier2_train_records": len(tier2_records),
        "total_train_records": len(records),
        "adapter_dir": str(adapter_dir),
    }
    if not args.skip_eval and adapter_dir.is_dir():
        eval_bugs = t2.mine_tier2_bugs(args.work_dir, per_repo=12)
        summary["eval_universal_ce"] = t2.evaluate_tier2(
            eval_bugs,
            args.work_dir,
            args.out / "eval",
            rerank_adapter=adapter_dir,
            rerank_depth=80,
            use_dense=True,
            cluster=True,
        )
    summary["elapsed_s"] = round(time.perf_counter() - t0, 1)
    (args.out / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2))
    shutil.rmtree(args.work_dir / "train-clones", ignore_errors=True)
    shutil.rmtree(args.work_dir / "tier2-clones", ignore_errors=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
