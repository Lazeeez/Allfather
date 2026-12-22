"""PACE ADR 0038 Track A: Calibrated Localizer-as-Agent-Tool & Retrieval Anchoring evaluation.

Runs 4 matched open-agent conditions (`none`, `raw_tool`, `calibrated_tool`,
`calibrated_probe_tool`) against node-local vLLM over bugs checked out in `$TMPDIR`,
writing resumable per-condition JSONL records and paired anchoring/efficiency summaries.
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

import open_agent  # noqa: E402

from allfather.eval.anchoring import (  # noqa: E402
    AgentOutcome,
    compare_conditions,
    summarize_condition,
)
from allfather.eval.metrics import score  # noqa: E402
from allfather.local import default_assets_dir  # noqa: E402

CONDITIONS = ("none", "raw_tool", "calibrated_tool", "calibrated_probe_tool")


def _parse_answer(text: str) -> dict | None:
    try:
        start = text.find("{")
        end = text.rfind("}")
        if start < 0 or end <= start:
            return None
        data = json.loads(text[start : end + 1])
        fns = data.get("functions")
        if isinstance(fns, list):
            return {"functions": fns[:10]}
    except json.JSONDecodeError:
        return None
    return None


def _checkout(repo: str, commit: str, work_dir: Path, mirror_dir: Path) -> Path | None:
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


def _stratify_bugs(bugs: list[dict[str, Any]], limit: int) -> list[dict[str, Any]]:
    if limit <= 0 or limit >= len(bugs):
        return bugs
    by_lang: dict[str, list[dict[str, Any]]] = {}
    for b in bugs:
        lang = str(b.get("project_language") or b.get("language") or "other")
        by_lang.setdefault(lang, []).append(b)
    selected: list[dict[str, Any]] = []
    langs = sorted(by_lang)
    i = 0
    while len(selected) < limit:
        added = False
        for lang in langs:
            bucket = by_lang[lang]
            if i < len(bucket) and len(selected) < limit:
                selected.append(bucket[i])
                added = True
        if not added:
            break
        i += 1
    return selected


def _extract_ranked(answer: dict | None) -> list[str]:
    if not isinstance(answer, dict):
        return []
    out: list[str] = []
    for item in answer.get("functions") or []:
        if isinstance(item, dict) and item.get("file") and item.get("name"):
            out.append(f"{item['file']}::{item['name']}")
    return out


def _to_anchoring_outcome(rec: dict[str, Any]) -> AgentOutcome:
    gold = set(rec.get("gold_functions") or [])
    ranked = _extract_ranked(rec.get("answer"))
    hit = bool(score(ranked, gold, (1, 5, 10)).hit[10] > 0) if gold else False
    init_top = tuple(str(x) for x in (rec.get("initial_top_k") or ()))
    loc_hit = bool(set(init_top[:10]) & gold) if init_top and gold else None
    usage = rec.get("usage") or {}
    return AgentOutcome(
        instance_id=str(rec["id"]),
        repo=str(rec.get("repo") or ""),
        hit=hit,
        predictions=tuple(ranked[:10]),
        turns=int(rec.get("turns") or 0),
        prompt_tokens=int(usage.get("prompt_tokens", 0)),
        completion_tokens=int(usage.get("completion_tokens", 0)),
        localizer_hit=loc_hit,
        localizer_top_k=init_top[:10],
        confidence_band=str(rec.get("initial_band") or "unknown"),
    )


def _build_report(records_by_cond: dict[str, dict[str, dict[str, Any]]]) -> dict[str, Any]:
    summaries: dict[str, Any] = {}
    rows_by_cond: dict[str, list[AgentOutcome]] = {}
    for cond, recs in records_by_cond.items():
        rows = [_to_anchoring_outcome(r) for r in recs.values()]
        rows_by_cond[cond] = rows
        if rows:
            summaries[cond] = summarize_condition(rows)
    comparisons: dict[str, Any] = {}
    if rows_by_cond.get("none"):
        for cond in ("raw_tool", "calibrated_tool", "calibrated_probe_tool"):
            if rows_by_cond.get(cond):
                comparisons[f"{cond}_vs_none"] = compare_conditions(
                    rows_by_cond["none"], rows_by_cond[cond]
                )
    if rows_by_cond.get("raw_tool") and rows_by_cond.get("calibrated_tool"):
        comparisons["calibrated_vs_raw"] = compare_conditions(
            rows_by_cond["raw_tool"], rows_by_cond["calibrated_tool"]
        )
    return {"conditions": summaries, "comparisons": comparisons}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--gold", type=Path, default=ROOT / "data" / "fresh-full" / "gold.jsonl")
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument(
        "--work-dir",
        type=Path,
        default=Path(os.environ.get("TMPDIR", "/tmp")) / "allfather-anchoring",
    )
    ap.add_argument("--model", required=True)
    ap.add_argument("--conditions", nargs="+", default=list(CONDITIONS), choices=list(CONDITIONS))
    ap.add_argument("--limit", type=int, default=60, help="Number of stratified bugs to run")
    args = ap.parse_args()

    args.out.mkdir(parents=True, exist_ok=True)
    bugs = [
        json.loads(ln) for ln in args.gold.read_text(encoding="utf-8").splitlines() if ln.strip()
    ]
    if args.limit > 0:
        bugs = _stratify_bugs(bugs, args.limit)

    records_by_cond: dict[str, dict[str, dict[str, Any]]] = {}
    for cond in args.conditions:
        p = args.out / f"cond_{cond}.jsonl"
        loaded: dict[str, dict[str, Any]] = {}
        if p.is_file():
            for ln in p.read_text(encoding="utf-8").splitlines():
                if ln.strip():
                    d = json.loads(ln)
                    loaded[str(d["id"])] = d
        records_by_cond[cond] = loaded

    mirror_dir = args.work_dir / "mirrors"
    checkouts_dir = args.work_dir / "checkouts"
    assets = default_assets_dir()
    t0 = time.perf_counter()

    for idx, bug in enumerate(bugs, start=1):
        bid = str(bug["id"])
        needed = [c for c in args.conditions if bid not in records_by_cond[c]]
        if not needed:
            continue
        co = _checkout(str(bug["repo"]), str(bug["base_commit"]), checkouts_dir, mirror_dir)
        if co is None:
            continue
        try:
            prompt = (
                "Find the functions or methods that must change to fix this bug report. "
                "Call the `answer` tool with up to 10 candidates, most likely first.\n\n"
                + str(bug.get("text") or "")[:6000]
            )
            for cond in needed:
                res = open_agent.run(
                    prompt,
                    co,
                    args.model,
                    True,
                    _parse_answer,
                    localizer_mode=cond,
                    assets_dir=assets,
                )
                rec = {
                    "id": bid,
                    "repo": bug["repo"],
                    "language": bug.get("language") or bug.get("project_language") or "",
                    "gold_functions": list(bug.get("gold_functions") or []),
                    **res,
                }
                with (args.out / f"cond_{cond}.jsonl").open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps(rec) + "\n")
                records_by_cond[cond][bid] = rec
        finally:
            shutil.rmtree(co / ".allfather", ignore_errors=True)
        if idx % 5 == 0 or idx == len(bugs):
            report = _build_report(records_by_cond)
            report["model"] = args.model
            report["elapsed_s"] = round(time.perf_counter() - t0, 1)
            (args.out / "summary.json").write_text(
                json.dumps(report, indent=2) + "\n", encoding="utf-8"
            )
            print(f"[{idx}/{len(bugs)}] updated anchoring summary", flush=True)

    report = _build_report(records_by_cond)
    report["model"] = args.model
    report["elapsed_s"] = round(time.perf_counter() - t0, 1)
    (args.out / "summary.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
