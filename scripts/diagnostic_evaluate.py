"""Verify collected diagnostic actions and report coverage, costs and offline consistency replay."""

from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))

from allfather.diagnosis.docker_runner import IMAGE_ID, reject_constant  # noqa: E402
from allfather.diagnosis.evaluation import summarize  # noqa: E402
from allfather.eval.execution import digest, make_plan  # noqa: E402
from scripts.diagnostic_actions import decisions, prepare, strict_object  # noqa: E402
from scripts.diagnostic_proposals import json_bytes  # noqa: E402
from scripts.diagnostic_review import document, finite, read, read_report  # noqa: E402


def verify_row(row: dict, item: dict, identity: str, image_id: str | None) -> None:
    expected = {
        "id": item["id"],
        "case_id": item["case_id"],
        "action_id": item["action"]["id"],
        "decision": item["review"]["decision"],
        "execution_manifest_sha256": identity,
        "training_eligible": False,
    }
    if any(row.get(k) != v for k, v in expected.items()) or not finite(row.get("seconds")):
        raise ValueError("action row identity, review or timing differs")
    status = row["status"]
    if item["review"]["decision"] != "approve":
        if (
            status != "not_approved"
            or "execution" in row
            or "outcome" in row
            or row["seconds"] != 0
        ):
            raise ValueError("unapproved action was not recorded as skipped")
        return
    if status in {"budget_exhausted", "setup_failed"}:
        if "execution" in row or "outcome" in row:
            raise ValueError("unexecuted action contains an execution or outcome")
        return
    if status not in {
        "observed",
        "unexpected_outcome",
        "invalid_observation",
        "execution_failed",
        "budget_exceeded",
    }:
        raise ValueError("unknown action status")
    execution = row["execution"]
    snapshot = execution["snapshot"]
    files = snapshot["files"]
    if (
        execution.get("script_sha256") != item["review"]["script_sha256"]
        or execution.get("image_id") != image_id
        or snapshot.get("commit") != item["base_commit"]
        or len(files) != len(item["source_sha256"])
        or {f["path"]: f["sha256"] for f in files} != item["source_sha256"]
    ):
        raise ValueError("executed script, image or source differs from the reviewed plan")
    limits = execution["limits"]
    expected_limits = {
        "max_output_bytes": 16384,
        "memory_mb": 512,
        "cpus": 1,
        "pids": 64,
        "network": "none",
    }
    if (
        set(limits) != set(expected_limits) | {"process_seconds"}
        or any(limits[k] != v for k, v in expected_limits.items())
        or not finite(limits["process_seconds"])
        or not 0 < limits["process_seconds"] <= 20
        or not finite(execution.get("total_seconds"))
        or execution["total_seconds"] > row["seconds"] + 1e-6
    ):
        raise ValueError("execution limits or cost accounting differ")
    if status == "budget_exceeded":
        if "outcome" in row:
            raise ValueError("late execution must not carry an accepted outcome")
        return
    if execution["status"] != "ok":
        if status != "execution_failed" or "outcome" in row:
            raise ValueError("failed execution must not carry an accepted outcome")
        return
    if (
        execution.get("returncode") != 0
        or execution.get("truncated") is not False
        or execution["cleanup"]["status"] != "ok"
    ):
        raise ValueError("successful execution has inconsistent exit/output/cleanup status")
    try:
        parsed = json.loads(
            execution["output"], object_pairs_hook=strict_object, parse_constant=reject_constant
        )
        if (
            not isinstance(parsed, dict)
            or set(parsed) != {"observation"}
            or not isinstance(parsed["observation"], str)
            or not 1 <= len(parsed["observation"]) <= 200
        ):
            raise ValueError("invalid categorical observation")
    except (TypeError, ValueError):
        if status != "invalid_observation" or "outcome" in row:
            raise ValueError("invalid stdout was recorded as an observation") from None
    else:
        expected_status = (
            "observed"
            if parsed["observation"] in item["action"]["predictions"].values()
            else "unexpected_outcome"
        )
        if status != expected_status or row.get("outcome") != parsed["observation"]:
            raise ValueError("recorded outcome/status differs from stdout and predictions")


def verify_collection(directory: Path, plan: dict) -> tuple[list[dict], dict]:
    raw_plan = read(directory / "action-plan.json")
    if raw_plan != json_bytes(plan) + b"\n":
        raise ValueError("collected action plan differs from freshly audited proposals/reviews")
    manifest_path = directory / "observations.execution.json"
    rows_path, summary_path = directory / "observations.jsonl", directory / "summary.json"
    files = {"action-plan.json": digest(raw_plan)}
    invocations = sorted(directory.glob("invocation-*.json"))
    if not manifest_path.exists():
        if rows_path.exists() or summary_path.exists() or invocations:
            raise ValueError("collection evidence has no execution manifest")
        return [], {
            "state": "not_collected",
            "files_sha256": files,
            "setup_seconds": 0,
            "collection_seconds": 0,
            "incomplete_invocations": 0,
        }
    manifest_bytes = read(manifest_path)
    manifest = json.loads(manifest_bytes)
    identity = digest(manifest_bytes)
    files[manifest_path.name] = identity
    recipe = manifest["recipe"]
    if (
        recipe["schema"] != "diagnostic-reviewed-action-run-v1"
        or recipe["plan_sha256"] != digest(raw_plan)
        or not finite(recipe["budget_seconds"])
        or recipe["budget_seconds"] <= 0
    ):
        raise ValueError("collection manifest does not bind this action plan/budget")
    approved = any(a["review"]["decision"] == "approve" for a in plan["actions"])
    image = recipe["docker"]
    if approved and (
        not image
        or not IMAGE_ID.fullmatch(image["image_id"])
        or not image["endpoint"].startswith(("unix://", "npipe://"))
    ):
        raise ValueError("collection requires a pinned local Docker image")
    if not approved and image is not None:
        raise ValueError("unapproved collection unexpectedly records Docker preflight")
    items = {
        a["id"]: {"repo": a["repo"], "base_commit": a["base_commit"], "text": a["issue"]}
        for a in plan["actions"]
    }
    if manifest != make_plan(list(items), items, recipe, 37):
        raise ValueError("collection IDs/order/input metadata differ")
    rows = []
    if rows_path.exists():
        raw_rows = read(rows_path)
        files[rows_path.name] = digest(raw_rows)
        rows = [
            json.loads(line, object_pairs_hook=strict_object, parse_constant=reject_constant)
            for line in raw_rows.splitlines()
        ]
    if [r["id"] for r in rows] != manifest["ids"][: len(rows)]:
        raise ValueError("observations are not a unique prefix of the frozen order")
    by_id = {a["id"]: a for a in plan["actions"]}
    for row in rows:
        verify_row(row, by_id[row["id"]], identity, image["image_id"] if image else None)
    complete = len(rows) == len(items)
    if summary_path.exists():
        summary = document(summary_path)
        expected = {
            "schema": "diagnostic-reviewed-action-summary-v1",
            "execution_manifest_sha256": identity,
            "observations_sha256": files.get("observations.jsonl"),
            "cases": plan["cases"],
            "review_counts": plan["review_counts"],
            "action_statuses": dict(Counter(r["status"] for r in rows)),
            "recorded_action_seconds": sum(r["seconds"] for r in rows),
            "training_eligible": False,
        }
        if not complete or any(summary.get(k) != v for k, v in expected.items()):
            raise ValueError("collection summary differs from recorded rows")
        files[summary_path.name] = digest(read(summary_path))
    setup, collection, incomplete = 0.0, 0.0, 0
    for path in invocations:
        row = document(path)
        if (
            row["execution_manifest_sha256"] != identity
            or not finite(row["setup_seconds"])
            or row["status"] not in {"started", "complete"}
        ):
            raise ValueError("invalid invocation cost/provenance")
        setup += row["setup_seconds"]
        if row["status"] == "complete":
            if not finite(row["collection_seconds"]):
                raise ValueError("invalid invocation duration")
            collection += row["collection_seconds"]
        else:
            incomplete += 1
        files[path.name] = digest(read(path))
    return rows, {
        "state": "recorded" if complete else "partial",
        "files_sha256": files,
        "setup_seconds": setup if invocations else None,
        "collection_seconds": collection if invocations and not incomplete else None,
        "recorded_complete_invocation_seconds": collection,
        "incomplete_invocations": incomplete,
        "missing_invocation_records": not bool(invocations),
        "missing_summary": not summary_path.exists(),
        "cost_scope": "Invocation totals and per-action costs overlap; do not add them. Interrupted/unrecorded work may be missing. Source hashes identify the recorded collector recipe, not authenticated execution.",
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--run", type=Path)
    source.add_argument("--archive", type=Path)
    parser.add_argument("--reviews", type=Path, required=True)
    parser.add_argument("--collection", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--budgets", nargs="+", type=float, default=[1, 5, 20, 60])
    args = parser.parse_args(argv)
    teacher = read_report(args.package, run=args.run, archive=args.archive)
    review_bytes = read(args.reviews)
    plan = prepare(teacher, decisions(review_bytes)) | {"reviews_sha256": digest(review_bytes)}
    rows, provenance = verify_collection(args.collection, plan)
    report = summarize(plan, rows, budgets=args.budgets)
    report["collection"] = provenance
    report["teacher_artifact_sha256"] = teacher["artifact_sha256"]
    report["teacher_costs"] = {
        "download_seconds": teacher["download"].get("seconds") if teacher["download"] else None,
        "setup_seconds": sum(s["preparation_seconds"] for s in teacher["setups"])
        if teacher["setups"]
        else None,
        "recorded_generation_seconds": sum(
            c["generation"]["seconds"] for c in teacher["cases"] if c["generation"]
        ),
        "scope": "Offline teacher preparation/generation costs, not consumer latency. Missing setup/download records are not evidence of zero cost; these components are not Slurm wall time.",
    }
    args.out.mkdir(parents=True, exist_ok=False)
    (args.out / "evaluation.json").write_bytes(json_bytes(report) + b"\n")
    with (args.out / "cases.csv").open("x", encoding="utf-8", newline="") as stream:
        fields = [
            "id",
            "teacher_status",
            "proposed_actions",
            "approved_actions",
            "recorded_actions",
            "docker_attempts",
            "unrecorded_actions",
        ]
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        for case in report["cases"]:
            writer.writerow(
                {
                    k: (
                        "'" + case[k]
                        if isinstance(case[k], str) and case[k].startswith(("=", "+", "-", "@"))
                        else case[k]
                    )
                    for k in fields
                }
            )
    print(
        json.dumps(
            {
                "cases": len(report["cases"]),
                "proposal_coverage": report["teacher_proposal_coverage"],
                "collection": provenance["state"],
                "diagnosis_accuracy": None,
            }
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
