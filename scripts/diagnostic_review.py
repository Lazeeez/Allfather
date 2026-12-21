"""Audit a returned teacher pilot against its original package and render an inert review packet.

This never imports the packaged Python, loads weights, or executes a proposed action.
Integrity is relative to the locally retained package, not proof of remote execution.
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import html
import json
import math
import re
import sys
import tarfile
import tempfile
from collections import Counter
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))

from allfather.eval.execution import digest, make_plan, source_hashes  # noqa: E402
from scripts.diagnostic_proposals import json_bytes, load_rows, validate_response  # noqa: E402
from scripts.diagnostic_stage_teacher import FILES, MODEL, REVISION  # noqa: E402
from scripts.diagnostic_teacher import messages, parse_completion  # noqa: E402

LEGACY_ASSET_SCANNER_SHA256 = "e4917309756be3b9e95fb82954f257b89857f8e4347e96243ef3dd17a3a9fdb7"


def read(path: Path) -> bytes:
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 10_000_000:
        raise ValueError(f"missing, linked or oversized artifact: {path.name}")
    return path.read_bytes()


def document(path: Path):
    return json.loads(read(path), parse_constant=lambda v: fail(f"nonfinite JSON: {v}"))


def fail(message):
    raise ValueError(message)


def finite(value):
    return type(value) in (int, float) and math.isfinite(value) and value >= 0


def verify_package(package: Path) -> dict:
    entries = {}
    for line in read(package / "FILES.sha256").decode().splitlines():
        sha, name = line.split("  ", 1)
        path = PurePosixPath(name)
        if (
            path.is_absolute()
            or ".." in path.parts
            or "\\" in name
            or ":" in name
            or name in entries
            or not (package / name).resolve().is_relative_to(package.resolve())
        ):
            fail("invalid package checksum path")
        if digest(read(package / name)) != sha:
            fail(f"package checksum mismatch: {name}")
        entries[name] = sha
    required = {"PACKAGE.json", "inputs/teacher-tasks.jsonl"}
    required.update(
        source_hashes(package, ["scripts/diagnostic_teacher.py", "scripts/diagnostic_proposals.py"])
    )
    if not required <= entries.keys():
        fail("package checksums omit required inputs/source")
    return {"sha256": digest(read(package / "FILES.sha256")), "files": entries}


def script_findings(action: dict) -> list[str]:
    """Conservative review warnings, separate from the frozen proposal contract.

    No execution or repair. Absence of these warnings is not execution approval.
    """
    tree = ast.parse(action["script"])
    literals = []
    for node in tree.body:
        if not isinstance(node, ast.Expr):
            return []
        try:
            literals.append(ast.literal_eval(node.value))
        except (ValueError, TypeError):
            return []
    if not literals:
        return ["empty_script_no_output"]
    findings = ["literal_only_no_output"]
    for value in literals:
        if isinstance(value, dict) and isinstance(value.get("observation"), str):
            observation = value["observation"]
            if observation not in action["predictions"].values():
                findings.append("literal_observation_not_predicted")
            if observation.lstrip().startswith(("import ", "from ")):
                findings.append("program_text_inside_literal_observation")
    return sorted(set(findings))


def action_pool(response: dict) -> dict:
    hypotheses, actions = response["hypotheses"], response["actions"]
    signatures = {}
    for hypothesis in hypotheses:
        signature = tuple(a["predictions"][hypothesis["id"]] for a in actions)
        signatures.setdefault(signature, []).append(hypothesis["id"])
    script_groups = {}
    for action in actions:
        script_groups.setdefault(digest(action["script"].encode()), []).append(action["id"])
    return {
        "non_discriminating_actions": [
            a["id"] for a in actions if len(set(a["predictions"].values())) == 1
        ],
        "indistinguishable_hypotheses": [ids for ids in signatures.values() if len(ids) > 1],
        "identical_script_groups": [ids for ids in script_groups.values() if len(ids) > 1],
        "script_findings": {a["id"]: script_findings(a) for a in actions},
        "scope": "Properties of tentative prediction tables and script text, not observed diagnostic utility.",
    }


def unpack_return(archive: Path, destination: Path, package: Path) -> Path:
    """Read only the expected return layout; never restore permissions or follow links."""
    if not archive.is_file() or archive.stat().st_size > 64 * 2**20:
        fail("return archive is missing or exceeds 64 MiB")
    members, names, jobs, total = [], set(), set(), 0
    with tarfile.open(archive, "r:gz") as source:
        for member in source:
            if len(members) >= 128 or member.name in names:
                fail("too many or duplicate archive entries")
            names.add(member.name)
            if member.isdir():
                if not re.fullmatch(r"runs(?:/logs|/teacher-[0-9]+)?", member.name):
                    fail("unexpected archive directory")
                directory_job = re.fullmatch(r"runs/teacher-([0-9]+)", member.name)
                if directory_job:
                    jobs.add(directory_job.group(1))
            elif member.isfile():
                match = re.fullmatch(
                    r"runs/teacher-([0-9]+)/(download\.json|generations\.execution\.json|generations\.jsonl|summary\.json|responses\.jsonl|proposals\.jsonl|setup-[0-9]+\.json|job\.json)",
                    member.name,
                )
                log = re.fullmatch(r"runs/logs/teacher-([0-9]+)\.log", member.name)
                if match or log:
                    jobs.add((match or log).group(1))
                elif member.name not in {"PACKAGE.json", "FILES.sha256"}:
                    fail("unexpected archive file")
                if member.size < 0 or member.size > 32 * 2**20:
                    fail("archive member exceeds 32 MiB")
                total += member.size
            else:
                fail("archive links and special files are unsupported")
            if total > 64 * 2**20:
                fail("expanded archive exceeds 64 MiB")
            members.append(member)
        if len(jobs) != 1 or not {"PACKAGE.json", "FILES.sha256"} <= names:
            fail("return archive must identify exactly one job and its package")
        for name in ("PACKAGE.json", "FILES.sha256"):
            if source.extractfile(name).read() != read(package / name):
                fail("returned package metadata differs from retained package")
        # All names and types are checked before creating any extracted file.
        destination.mkdir(parents=True, exist_ok=False)
        for member in members:
            if member.isdir():
                (destination / member.name).mkdir(parents=True, exist_ok=True)
                continue
            path = destination / member.name
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("xb") as stream:
                stream.write(source.extractfile(member).read())
    return destination / "runs" / ("teacher-" + next(iter(jobs)))


def audit(package: Path, run: Path) -> dict:
    if not run.is_dir():
        fail("returned run directory does not exist")
    verified = verify_package(package)
    tasks_path = package / "inputs/teacher-tasks.jsonl"
    tasks = {t["id"]: t for t in load_rows(tasks_path)}
    for task in tasks.values():
        messages(task)
    metadata = document(package / "PACKAGE.json")
    if metadata["task_ids"] != list(tasks):
        fail("package task IDs differ")
    files = {}
    for name in (
        "download.json",
        "generations.execution.json",
        "generations.jsonl",
        "summary.json",
        "responses.jsonl",
        "proposals.jsonl",
    ):
        if (run / name).exists():
            files[name] = digest(read(run / name))
    download = document(run / "download.json") if "download.json" in files else None
    if download and (
        download.get("model") != MODEL
        or download.get("revision") != REVISION
        or download.get("files") != FILES
        or download.get("status") not in {"started", "complete", "failed"}
    ):
        fail("staging record differs from pinned pilot model")
    rows, identity, teacher = [], None, None
    if "generations.execution.json" not in files:
        if set(files) - {"download.json"}:
            fail("generation artifacts have no execution manifest")
    else:
        manifest = document(run / "generations.execution.json")
        recipe = manifest["recipe"]
        expected = {
            "schema": "diagnostic-teacher-run-v1",
            "tasks_sha256": digest(read(tasks_path)),
            "sources": source_hashes(
                package, ["scripts/diagnostic_teacher.py", "scripts/diagnostic_proposals.py"]
            ),
            "max_input_tokens": 12000,
            "max_new_tokens": 4096,
            "generation_seconds": 120,
            "decoding": "greedy",
            "seed": 37,
        }
        if set(recipe) != set(expected) | {"teacher", "assets", "python", "libraries"}:
            fail("unexpected recipe fields")
        if any(recipe.get(k) != v for k, v in expected.items()):
            fail("execution recipe differs from packaged pilot")
        if (
            not isinstance(recipe["python"], str)
            or not recipe["python"]
            or set(recipe["libraries"]) != {"torch", "transformers"}
            or not all(isinstance(v, str) and v for v in recipe["libraries"].values())
        ):
            fail("missing runtime provenance")
        assets = recipe["assets"]
        # The original v1 runner also hashed snapshot_download's tree-cache JSON.
        # Retain that exact legacy identity; accept no other unrequested asset.
        legacy_cache = f".cache/huggingface/trees/{REVISION}.json"
        allowed_names = [set(FILES)]
        if recipe["sources"]["scripts/diagnostic_teacher.py"] == LEGACY_ASSET_SCANNER_SHA256:
            allowed_names.append(set(FILES) | {legacy_cache})
        if set(assets) not in allowed_names or any(
            not isinstance(v, str) or len(v) != 64 or any(c not in "0123456789abcdef" for c in v)
            for v in assets.values()
        ):
            fail("invalid model asset hashes")
        teacher = {"model": MODEL, "revision": "sha256:" + digest(json_bytes(assets))}
        if recipe["teacher"] != teacher:
            fail("teacher identity differs from model asset hashes")
        items = {
            k: {
                "repo": t["context"]["repo"],
                "base_commit": t["context"]["base_commit"],
                "text": t["context"]["issue"],
            }
            for k, t in tasks.items()
        }
        if manifest != make_plan(list(tasks), items, recipe, 37):
            fail("execution order or task metadata differs")
        identity = files["generations.execution.json"]
        if "generations.jsonl" in files:
            rows = load_rows(run / "generations.jsonl")
        if [r["id"] for r in rows] != manifest["ids"][: len(rows)]:
            fail("generation IDs are not a prefix of the frozen execution order")
        for row in rows:
            if row.get("execution_manifest_sha256") != identity or not finite(row.get("seconds")):
                fail("generation manifest identity or timing differs")
            if row.get("status") not in {
                "ok",
                "invalid_proposal",
                "context_too_long",
                "generation_failed",
            }:
                fail("unknown generation status")
            if row["status"] in {"ok", "invalid_proposal"}:
                try:
                    response = parse_completion(tasks[row["id"]], row["completion"], teacher)
                except (KeyError, TypeError, ValueError):
                    if row["status"] == "ok":
                        fail("successful generation has an invalid completion")
                else:
                    if row["status"] != "ok" or row.get("response") != response:
                        fail("recorded response/status differs from raw completion")
            if row["status"] != "ok" and "response" in row:
                fail("failed generation contains an accepted response")
    complete = len(rows) == len(tasks)
    valid = [r for r in rows if r["status"] == "ok"]
    setups = []
    for path in sorted(run.glob("setup-*.json")):
        setup = document(path)
        if (
            identity is None
            or setup.get("execution_manifest_sha256") != identity
            or not finite(setup.get("preparation_seconds"))
        ):
            fail("setup provenance differs from execution")
        setups.append(setup)
        files[path.name] = digest(read(path))
    if "summary.json" in files:
        summary = document(run / "summary.json")
        expected = {
            "schema": "diagnostic-teacher-summary-v1",
            "execution_manifest_sha256": identity,
            "teacher": teacher,
            "cases": len(rows),
            "valid_proposals": len(valid),
            "generation_seconds": sum(r["seconds"] for r in rows),
            "generation_sha256": files.get("generations.jsonl"),
            "training_eligible": False,
        }
        if not complete or any(summary.get(k) != v for k, v in expected.items()):
            fail("summary differs from recorded generations")
    for name in ("responses.jsonl", "proposals.jsonl"):
        if name in files:
            if not complete or len(valid) != len(tasks):
                fail("export exists for incomplete or invalid batch")
            expected = [r["response"] for r in rows]
            if name == "proposals.jsonl":
                expected = [validate_response(tasks[r["id"]], r) for r in expected]
            if json_bytes(load_rows(run / name)) != json_bytes(expected):
                fail(f"{name} differs from verified generation records")
    by_id = {r["id"]: r for r in rows}
    cases = []
    for case_id, task in tasks.items():
        row = by_id.get(case_id)
        case = {
            "id": case_id,
            "task": task,
            "status": row["status"] if row else "not_recorded",
            "generation": row,
        }
        if row and row["status"] == "ok":
            case["action_pool"] = action_pool(row["response"])
        cases.append(case)
    job = document(run / "job.json") if (run / "job.json").exists() else None
    if job is not None:
        if (
            job.get("schema") != "diagnostic-node-local-job-v1"
            or not isinstance(job.get("job_id"), str)
            or not job["job_id"].isdigit()
            or run.name != "teacher-" + job["job_id"]
            or type(job.get("exit_code")) is not int
            or not 0 <= job["exit_code"] <= 255
            or job.get("training_eligible") is not False
        ):
            fail("invalid node-local job record")
        files["job.json"] = digest(read(run / "job.json"))
    return {
        "schema": "diagnostic-teacher-review-v1",
        "job": job,
        "package_sha256": verified["sha256"],
        "source_commit": metadata["source_commit"],
        "artifact_sha256": files,
        "execution_manifest_sha256": identity,
        "download": download,
        "setups": setups,
        "missing_artifacts": [
            name
            for name in (
                "download.json",
                "generations.execution.json",
                "generations.jsonl",
                "summary.json",
            )
            if name not in files
        ]
        + ([] if setups else ["setup-*.json"]),
        "expected_cases": len(tasks),
        "recorded_cases": len(rows),
        "valid_proposals": len(valid),
        "complete": complete,
        "statuses": dict(Counter(c["status"] for c in cases)),
        "cases": cases,
        "training_eligible": False,
        "scope": "Consistency against the retained local package, not attestation of remote execution or model quality. Missing and failed cases remain in the denominator. No scripts executed.",
    }


def render(report: dict) -> str:
    def block(value):
        text = value if isinstance(value, str) else json.dumps(value, indent=2, ensure_ascii=False)
        return "<pre>" + html.escape(text) + "</pre>"

    parts = [
        "<!doctype html><html lang='en'><meta charset='utf-8'><meta name='viewport' content='width=device-width'><meta http-equiv='Content-Security-Policy' content=\"default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'\"><title>Diagnostic teacher review</title><style>body{max-width:1000px;margin:2rem auto;padding:0 1rem;font:16px system-ui}pre{white-space:pre-wrap;overflow-wrap:anywhere;background:#f2f3f5;padding:1rem}section{border-top:2px solid #aaa;margin-top:2rem}summary{cursor:pointer}</style><h1>Diagnostic teacher review</h1>"
    ]
    parts.append(block({k: v for k, v in report.items() if k != "cases"}))
    parts.append(
        "<p>Review whether each script tests the stated hypotheses using the declared source. Check predicted categories, environmental assumptions, hard-coded conclusions, and unsupported claims. A prediction table can distinguish hypotheses while its script has no diagnostic value. Approval of a script is separate from validation of its outcomes.</p>"
    )
    for case in report["cases"]:
        parts.append(
            "<section><h2>"
            + html.escape(case["id"])
            + " — "
            + html.escape(case["status"])
            + "</h2>"
        )
        parts.append(
            "<details><summary>Original public context</summary>"
            + block(case["task"]["context"])
            + "</details>"
        )
        row = case["generation"]
        if row and row["status"] == "ok":
            parts.append("<h3>Prediction-table checks</h3>" + block(case["action_pool"]))
            parts.append("<h3>Hypotheses</h3>" + block(row["response"]["hypotheses"]))
            for action in row["response"]["actions"]:
                parts.append("<h3>" + html.escape(action["id"]) + "</h3>" + block(action))
        else:
            parts.append(block(row or "No generation recorded; do not remove this case."))
        parts.append("</section>")
    return "".join(parts) + "</html>"


def read_report(package: Path, *, run: Path | None = None, archive: Path | None = None) -> dict:
    if (run is None) == (archive is None):
        fail("provide exactly one returned run directory or archive")
    if archive:
        verify_package(package)
        with tempfile.TemporaryDirectory(prefix="allfather-teacher-review-") as temporary:
            extracted = unpack_return(archive, Path(temporary) / "return", package)
            report = audit(package, extracted)
        report["return_archive_sha256"] = digest(archive.read_bytes())
        return report
    return audit(package, run)


def review_template(report: dict) -> list[dict]:
    reviews = []
    for case in report["cases"]:
        if case["status"] != "ok":
            continue
        response = case["generation"]["response"]
        for action in response["actions"]:
            reviews.append(
                {
                    "case_id": case["id"],
                    "action_id": action["id"],
                    "context_sha256": case["task"]["context_sha256"],
                    "response_sha256": digest(json_bytes(response)),
                    "script_sha256": hashlib.sha256(action["script"].encode()).hexdigest(),
                    "decision": "pending",
                    "reviewer": "",
                    "reviewer_kind": "unspecified",
                    "rationale": "",
                }
            )
    return reviews


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--package", type=Path, required=True, help="original locally retained package"
    )
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--run", type=Path, help="returned teacher-JOBID directory")
    source.add_argument("--archive", type=Path, help="bounded teacher-JOBID-return.tar.gz archive")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    report = read_report(args.package, run=args.run, archive=args.archive)
    reviews = review_template(report)
    args.out.mkdir(parents=True, exist_ok=False)
    (args.out / "audit.json").write_text(
        json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8", newline="\n"
    )
    (args.out / "review.html").write_text(render(report), encoding="utf-8", newline="\n")
    (args.out / "reviews.jsonl").write_text(
        "".join(json.dumps(r) + "\n" for r in reviews), encoding="utf-8", newline="\n"
    )
    print(
        json.dumps(
            {
                k: report[k]
                for k in (
                    "expected_cases",
                    "recorded_cases",
                    "valid_proposals",
                    "statuses",
                    "complete",
                )
            }
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
