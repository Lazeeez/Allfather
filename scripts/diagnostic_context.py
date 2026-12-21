"""Export bounded public source evidence for local/PACE hypothesis proposal; no model calls."""

from __future__ import annotations

import argparse
import json
import platform
import sys
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))

from allfather.diagnosis.snapshot import Snapshot, SnapshotError  # noqa: E402
from allfather.diagnosis.source_actions import observe, propose  # noqa: E402
from allfather.eval.execution import bind_run, digest, make_plan, source_hashes  # noqa: E402
from scripts.diagnostic_repositories import source_actions, validate, write_json  # noqa: E402


def collect(case: dict, cache: Path) -> dict:
    tick = time.perf_counter()
    # Deliberately omit even the existing hand-authored probe declarations.
    row = {
        "schema": "diagnostic-public-context-v1",
        "id": case["id"],
        "repo": case["repo"],
        "base_commit": case["base_commit"],
        "issue": case["text"],
        "training_eligible": False,
    }
    try:
        snapshot = Snapshot(cache / (case["repo"].replace("/", "__") + ".git"), case["base_commit"])
        plan = propose(snapshot, case["text"], source_actions(case["text"], snapshot))
        row.update(
            tree=snapshot.tree,
            plan=plan,
            observations=[observe(snapshot, action) for action in plan["actions"]],
        )
        row["status"] = (
            "collected"
            if row["observations"]
            and not plan["failures"]
            and all(o["status"] == "ok" for o in row["observations"])
            else "partial"
        )
    except (SnapshotError, OSError, UnicodeError) as error:
        row.update(status="snapshot_unavailable", detail=str(error))
    return row | {"seconds": time.perf_counter() - tick}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--manifest", type=Path, default=ROOT / "data/research/diagnostic-natural-v1.json"
    )
    parser.add_argument("--cache", type=Path, default=ROOT / ".cache/repos")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--plan-only", action="store_true")
    args = parser.parse_args(argv)
    manifest = json.loads(args.manifest.read_bytes())
    validate(manifest)
    cases = {case["id"]: case for case in manifest["cases"]}
    recipe = {
        "schema": "diagnostic-context-recipe-v1",
        "manifest_sha256": digest(args.manifest.read_bytes()),
        "sources": source_hashes(
            ROOT, ["scripts/diagnostic_context.py", "scripts/diagnostic_repositories.py"]
        ),
        "python": sys.version,
        "platform": platform.platform(),
        "cache": str(args.cache.resolve()),
    }
    plan = make_plan(list(cases), cases, recipe, manifest["seed"])
    target = args.out / "contexts.jsonl"
    identity, done = bind_run(target, plan)
    if args.plan_only:
        print(f"Frozen {len(cases)} public context tasks; no source reads")
        return 0
    for case_id in plan["ids"]:
        if case_id not in done:
            row = collect(cases[case_id], args.cache) | {"execution_manifest_sha256": identity}
            with target.open("a", encoding="utf-8") as stream:
                stream.write(json.dumps(row, allow_nan=False) + "\n")
    rows = [json.loads(line) for line in target.read_bytes().splitlines()]
    summary = {
        "schema": "diagnostic-context-summary-v1",
        "scope": "Exposed exploratory issues; source evidence only, no hypotheses or natural-bug training labels.",
        "execution_manifest_sha256": identity,
        "contexts_sha256": digest(target.read_bytes()),
        "cases": len(rows),
        "statuses": dict(Counter(r["status"] for r in rows)),
        "source_actions": sum(len(r.get("observations", [])) for r in rows),
        "seconds": sum(r["seconds"] for r in rows),
        "training_eligible": False,
    }
    write_json(args.out / "summary.json", summary)
    print(json.dumps(summary, indent=2))
    return int(any(r["status"] != "collected" for r in rows))


if __name__ == "__main__":
    raise SystemExit(main())
