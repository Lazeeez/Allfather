"""Bind review decisions to verified proposals and optionally collect bounded local observations.

The default prepares a plan without Docker or execution. --execute-approved runs only
explicitly approved scripts in the existing local container runner. Reviews are operator
declarations, not proof of independence, correctness or research-label eligibility.
"""

from __future__ import annotations

import argparse
import json
import math
import platform
import sys
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))

from allfather.diagnosis import docker_runner  # noqa: E402
from allfather.diagnosis.snapshot import REPO, SHA, Snapshot, SnapshotError, safe_path  # noqa: E402
from allfather.eval.execution import bind_run, digest, make_plan, source_hashes  # noqa: E402
from scripts.diagnostic_proposals import json_bytes  # noqa: E402
from scripts.diagnostic_review import read, read_report, review_template  # noqa: E402

SCOPE = "Reviewed-action observations on exposed exploratory cases. Approval and matching a predicted category do not establish a root cause, a successful repair or a training label."


def decisions(raw: bytes) -> list[dict]:
    if len(raw) > 10_000_000:
        raise ValueError("review file exceeds bound")
    return [
        json.loads(
            line, object_pairs_hook=strict_object, parse_constant=docker_runner.reject_constant
        )
        for line in raw.splitlines()
    ]


def prepare(report: dict, reviews: list[dict]) -> dict:
    templates = {(r["case_id"], r["action_id"]): r for r in review_template(report)}
    accepted = {}
    editable = {"decision", "reviewer", "reviewer_kind", "rationale"}
    for row in reviews:
        if not isinstance(row, dict) or not all(
            isinstance(row.get(k), str)
            for k in ("case_id", "action_id", "decision", "reviewer_kind")
        ):
            raise ValueError("invalid review row")
        key = (row["case_id"], row["action_id"])
        if key not in templates or key in accepted:
            raise ValueError("unknown or duplicate reviewed action")
        expected = templates[key]
        if set(row) != set(expected) or any(
            row[k] != expected[k] for k in expected.keys() - editable
        ):
            raise ValueError("review does not bind the exact context, response and script")
        if row["decision"] not in {"pending", "approve", "reject", "defer"}:
            raise ValueError("unknown review decision")
        if row["reviewer_kind"] not in {"unspecified", "author", "assistant", "independent"}:
            raise ValueError("unknown declared reviewer kind")
        if any(
            not isinstance(row[k], str) or len(row[k]) > limit
            for k, limit in (("reviewer", 200), ("rationale", 4000))
        ):
            raise ValueError("invalid review attribution or rationale")
        if row["decision"] != "pending" and (
            not row["reviewer"].strip()
            or not row["rationale"].strip()
            or row["reviewer_kind"] == "unspecified"
        ):
            raise ValueError("decided reviews require attribution, kind and rationale")
        accepted[key] = row
    if set(accepted) != set(templates):
        raise ValueError(
            "review rows must cover every generated action, retaining pending decisions"
        )
    actions, cases = [], []
    for case in report["cases"]:
        cases.append({"id": case["id"], "teacher_status": case["status"]})
        if case["status"] != "ok":
            continue
        task = case["task"]
        context = task["context"]
        if (
            not REPO.fullmatch(context["repo"])
            or any(p in {".", ".."} for p in context["repo"].split("/"))
            or not SHA.fullmatch(context["base_commit"])
        ):
            raise ValueError("invalid pinned repository identity")
        evidence = {}
        for observation in context["observations"]:
            if observation["status"] == "ok":
                source = observation["evidence"]
                path, sha = source["path"], source["sha256"]
                safe_path(path)
                if (
                    not isinstance(sha, str)
                    or len(sha) != 64
                    or any(c not in "0123456789abcdef" for c in sha)
                ):
                    raise ValueError("invalid public source digest")
                if path in evidence and evidence[path] != sha:
                    raise ValueError("inconsistent source hashes in public context")
                evidence[path] = sha
        for action in case["generation"]["response"]["actions"]:
            reviewed = accepted[(case["id"], action["id"])]
            for path in action["source_paths"]:
                safe_path(path)
                if path not in evidence:
                    raise ValueError("action lacks observed source provenance")
            actions.append(
                {
                    "id": digest(json_bytes([case["id"], action["id"]])),
                    "case_id": case["id"],
                    "repo": context["repo"],
                    "base_commit": context["base_commit"],
                    "issue": context["issue"],
                    "action": action,
                    "review": reviewed,
                    "source_sha256": {p: evidence[p] for p in action["source_paths"]},
                }
            )
    return {
        "schema": "diagnostic-reviewed-action-plan-v1",
        "scope": SCOPE,
        "package_sha256": report["package_sha256"],
        "teacher_execution_manifest_sha256": report["execution_manifest_sha256"],
        "teacher_artifact_sha256": report["artifact_sha256"],
        "cases": cases,
        "actions": actions,
        "review_counts": dict(Counter(r["decision"] for r in reviews)),
        "training_eligible": False,
        "review_scope": "Reviewer kind and identity are declarations, not verified independence or an authenticated authorization mechanism.",
    }


def strict_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate observation key")
        result[key] = value
    return result


def collect(
    item: dict, cache: Path, image: dict, *, seconds: float, clock=time.perf_counter
) -> dict:
    started = clock()
    row = {
        "id": item["id"],
        "case_id": item["case_id"],
        "action_id": item["action"]["id"],
        "decision": item["review"]["decision"],
        "training_eligible": False,
    }
    if item["review"]["decision"] != "approve":
        return row | {"status": "not_approved", "seconds": 0}
    if seconds <= 0:
        return row | {"status": "budget_exhausted", "seconds": 0}
    try:
        if digest(item["action"]["script"].encode()) != item["review"]["script_sha256"] or set(
            item["source_sha256"]
        ) != set(item["action"]["source_paths"]):
            raise ValueError("action content differs from its reviewed binding")
        snapshot = Snapshot(cache / (item["repo"].replace("/", "__") + ".git"), item["base_commit"])
        if any(digest(snapshot.read(path)) != sha for path, sha in item["source_sha256"].items()):
            raise ValueError("cached source differs from the teacher's public evidence")
        remaining = seconds - (clock() - started)
        if remaining <= 0:
            return row | {"status": "budget_exhausted", "seconds": clock() - started}
        execution = docker_runner.execute(
            snapshot,
            item["action"]["source_paths"],
            item["action"]["script"].encode(),
            image["image_id"],
            seconds=min(20, remaining),
        )
        row["execution"] = execution
        if clock() - started > seconds:
            row["status"] = "budget_exceeded"
        elif execution["status"] != "ok":
            row["status"] = "execution_failed"
        else:
            try:
                observation = json.loads(
                    execution["output"],
                    object_pairs_hook=strict_object,
                    parse_constant=docker_runner.reject_constant,
                )
                if not isinstance(observation, dict) or set(observation) != {"observation"}:
                    raise ValueError("expected exactly one observation field")
                outcome = observation["observation"]
                if not isinstance(outcome, str) or not 0 < len(outcome) <= 200:
                    raise ValueError("expected a bounded categorical string")
                row["outcome"] = outcome
                row["status"] = (
                    "observed"
                    if outcome in item["action"]["predictions"].values()
                    else "unexpected_outcome"
                )
            except (TypeError, ValueError) as error:
                row.update(status="invalid_observation", detail=str(error))
    except (SnapshotError, OSError, ValueError) as error:
        row.update(status="setup_failed", detail=str(error))
    return row | {"seconds": clock() - started}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--run", type=Path)
    source.add_argument("--archive", type=Path)
    parser.add_argument("--reviews", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--execute-approved", action="store_true")
    parser.add_argument("--cache", type=Path, default=ROOT / ".cache/repos")
    parser.add_argument("--image", default="python:3.12-slim")
    parser.add_argument("--budget-seconds", type=float, default=300)
    args = parser.parse_args(argv)
    if not math.isfinite(args.budget_seconds) or args.budget_seconds <= 0:
        parser.error("finite positive collection budget required")
    setup_started = time.perf_counter()
    report = read_report(args.package, run=args.run, archive=args.archive)
    review_bytes = read(args.reviews)
    plan = prepare(report, decisions(review_bytes)) | {"reviews_sha256": digest(review_bytes)}
    raw = json_bytes(plan) + b"\n"
    args.out.mkdir(parents=True, exist_ok=True)
    frozen = args.out / "action-plan.json"
    if frozen.exists():
        if frozen.read_bytes() != raw:
            raise ValueError("action plan changed; use a fresh output directory")
    else:
        with frozen.open("xb") as stream:
            stream.write(raw)
    if not args.execute_approved:
        print(
            f"Prepared {len(plan['actions'])} actions: {plan['review_counts']}; no Docker or execution"
        )
        return 0
    if not plan["actions"]:
        print("No valid teacher actions; all original cases remain recorded in action-plan.json")
        return 0
    approved = any(a["review"]["decision"] == "approve" for a in plan["actions"])
    image = docker_runner.resolve_image(args.image) if approved else None
    recipe = {
        "schema": "diagnostic-reviewed-action-run-v1",
        "plan_sha256": digest(raw),
        "sources": source_hashes(
            ROOT,
            [
                "scripts/diagnostic_actions.py",
                "scripts/diagnostic_review.py",
                "scripts/diagnostic_proposals.py",
                "scripts/diagnostic_teacher.py",
            ],
        ),
        "python": sys.version,
        "platform": platform.platform(),
        "docker": image,
        "cache": str(args.cache.resolve()),
        "budget_seconds": args.budget_seconds,
    }
    items = {
        a["id"]: {"repo": a["repo"], "base_commit": a["base_commit"], "text": a["issue"]}
        for a in plan["actions"]
    }
    execution_plan = make_plan(list(items), items, recipe, 37)
    target = args.out / "observations.jsonl"
    identity, done = bind_run(target, execution_plan)
    rows = (
        [json.loads(line) for line in target.read_bytes().splitlines()] if target.exists() else []
    )
    previous_summary = args.out / "summary.json"
    if previous_summary.exists() and json.loads(read(previous_summary)).get(
        "observations_sha256"
    ) != digest(target.read_bytes()):
        raise ValueError("completed observations differ from their recorded summary")
    if [r["id"] for r in rows] != execution_plan["ids"][: len(rows)]:
        raise ValueError("stored observations do not follow the frozen action order")
    if any(
        not isinstance(r.get("seconds"), (int, float))
        or not math.isfinite(r["seconds"])
        or r["seconds"] < 0
        for r in rows
    ):
        raise ValueError("invalid prior collection timings")
    spent = sum(r["seconds"] for r in rows)
    setup_seconds = time.perf_counter() - setup_started
    invocation_path = args.out / f"invocation-{time.time_ns()}.json"
    invocation = {
        "execution_manifest_sha256": identity,
        "setup_seconds": setup_seconds,
        "prior_recorded_action_seconds": spent,
        "status": "started",
    }
    invocation_path.write_bytes(json_bytes(invocation) + b"\n")
    started = time.perf_counter()
    actions = {a["id"]: a for a in plan["actions"]}
    for action_id in execution_plan["ids"]:
        if action_id in done:
            continue
        remaining = args.budget_seconds - spent - (time.perf_counter() - started)
        row = collect(actions[action_id], args.cache, image, seconds=remaining) | {
            "execution_manifest_sha256": identity
        }
        with target.open("ab") as stream:
            stream.write(json_bytes(row) + b"\n")
        rows.append(row)
        print(f"{row['case_id']} / {row['action_id']}: {row['status']}", flush=True)
    summary = {
        "schema": "diagnostic-reviewed-action-summary-v1",
        "scope": SCOPE,
        "execution_manifest_sha256": identity,
        "observations_sha256": digest(target.read_bytes()),
        "cases": plan["cases"],
        "review_counts": plan["review_counts"],
        "action_statuses": dict(Counter(r["status"] for r in rows)),
        "recorded_action_seconds": sum(r["seconds"] for r in rows),
        "invocation_setup_seconds": setup_seconds,
        "invocation_collection_seconds": time.perf_counter() - started,
        "timing_scope": "Budget includes per-action snapshot reads, process execution and cleanup; validation/Docker preflight is recorded separately. Cleanup and process-start overhead can exceed the collection bound. Completed rows, including failures, are not retried.",
        "training_eligible": False,
    }
    invocation.update(
        status="complete", collection_seconds=summary["invocation_collection_seconds"]
    )
    invocation_path.write_bytes(json_bytes(invocation) + b"\n")
    (args.out / "summary.json").write_bytes(json_bytes(summary) + b"\n")
    print(json.dumps(summary, indent=2))
    return int(any(r["status"] not in {"observed", "not_approved"} for r in rows))


if __name__ == "__main__":
    raise SystemExit(main())
