"""Collect exploratory natural-issue evidence from cached commits; optional local Docker probes."""

from __future__ import annotations

import argparse
import json
import platform
import re
import sys
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from allfather.diagnosis import docker_runner  # noqa: E402
from allfather.diagnosis.snapshot import REPO, SHA, Snapshot, SnapshotError, safe_path  # noqa: E402
from allfather.eval.execution import bind_run, digest, make_plan, source_hashes  # noqa: E402

SCOPE = "Exploratory observations from previously inspected natural issues; not a confirmation set, reproduction benchmark or training labels."
CASE_KEYS = {"id", "repo", "issue", "base_commit", "text", "probes"}


def prepare(rows: list[dict], *, projects: int = 3, issues: int = 2, seed: int = 37) -> dict:
    if projects < 1 or issues < 1:
        raise ValueError("positive project and issue counts required")
    public = [
        {key: r[key] for key in ("id", "repo", "issue", "base_commit", "text")}
        for r in rows
        if r["language"] == "python"
    ]

    def order(value):
        return digest(f"{seed}:{value}".encode())

    repos = sorted({r["repo"].casefold() for r in public}, key=order)[:projects]
    selected = []
    for repo in repos:
        candidates = sorted(
            [r for r in public if r["repo"].casefold() == repo], key=lambda r: order(r["id"])
        )
        wanted = list(dict.fromkeys(r["issue"] for r in candidates))[:issues]
        selected.extend(r | {"probes": []} for r in candidates if r["issue"] in wanted)
    if not selected:
        raise ValueError("no eligible Python issues")
    return {
        "schema": "diagnostic-natural-cases-v1",
        "scope": SCOPE,
        "seed": seed,
        "selection": "SHA256(seed:lowercase repo), then SHA256(seed:row ID); keep all PR rows for selected underlying issues. No gold or saved outcomes used.",
        "report_source": "Stored issue text; completeness and initial-report timestamp have not been independently verified.",
        "cases": selected,
    }


def validate(manifest: dict) -> None:
    if manifest.get("schema") != "diagnostic-natural-cases-v1" or not manifest.get("cases"):
        raise ValueError("invalid natural-issue manifest")
    ids = set()
    for case in manifest["cases"]:
        if set(case) != CASE_KEYS or case["id"] in ids:
            raise ValueError("duplicate case or nonpublic fields in manifest")
        ids.add(case["id"])
        if not REPO.fullmatch(case["repo"]) or any(
            p in {".", ".."} for p in case["repo"].split("/")
        ):
            raise ValueError("invalid repository name")
        if not SHA.fullmatch(case["base_commit"]):
            raise ValueError("full commit SHA required")
        if not isinstance(case["text"], str) or not case["text"]:
            raise ValueError("issue text required")
        probe_ids = set()
        for probe in case["probes"]:
            if set(probe) != {"id", "script", "script_sha256", "source_paths", "scope"}:
                raise ValueError("invalid probe declaration")
            if probe["id"] in probe_ids:
                raise ValueError("duplicate probe ID")
            probe_ids.add(probe["id"])
            safe_path(probe["script"])
            original = ROOT / probe["script"]
            script = original.resolve()
            if not script.is_relative_to(ROOT) or any(
                p.is_symlink() for p in [original, *original.parents]
            ):
                raise ValueError("probe script must be in this repository")
            if digest(script.read_bytes()) != probe["script_sha256"]:
                raise ValueError("probe script changed; regenerate the manifest")
            if not probe["source_paths"]:
                raise ValueError("probe requires an explicit source file set")
            for path in probe["source_paths"]:
                safe_path(path)


def source_actions(text: str, snapshot: Snapshot, limit: int = 6) -> list[str]:
    """Resolve paths mentioned by the report, then common dependency manifests; no gold."""
    mentions = re.findall(r"[A-Za-z0-9_./-]+\.(?:py|toml|yaml|yml|json|cfg|ini|txt)\b", text)
    regular = [p for p, e in snapshot.entries.items() if e["mode"] in {"100644", "100755"}]
    selected = []
    for mention in mentions:
        matches = sorted(
            p
            for p in regular
            if p == mention or p.endswith("/" + mention) or mention.endswith("/" + p)
        )
        for path in matches:
            if path not in selected:
                selected.append(path)
    for path in ("pyproject.toml", "setup.cfg", "requirements.txt", "setup.py"):
        if path in regular and path not in selected:
            selected.append(path)
    return selected[:limit]


def collect(case: dict, cache: Path, image: dict | None) -> dict:
    started = time.perf_counter()
    row = {
        "schema": "diagnostic-natural-observations-v1",
        "id": case["id"],
        "public_case": case,
        "observations": [],
    }
    try:
        snapshot = Snapshot(cache / (case["repo"].replace("/", "__") + ".git"), case["base_commit"])
    except (SnapshotError, OSError, UnicodeError) as error:
        return row | {
            "status": "snapshot_unavailable",
            "detail": str(error),
            "seconds": time.perf_counter() - started,
        }
    row["tree"] = snapshot.tree
    paths = source_actions(case["text"], snapshot)
    row["candidate_source_paths"] = paths
    for path in paths:
        tick = time.perf_counter()
        try:
            evidence = snapshot.excerpt(path)
            observation = {"kind": "read_file", "path": path, "status": "ok", "evidence": evidence}
        except (SnapshotError, OSError, UnicodeError) as error:
            observation = {
                "kind": "read_file",
                "path": path,
                "status": "source_unavailable",
                "detail": str(error),
            }
        row["observations"].append(observation | {"seconds": time.perf_counter() - tick})
    for probe in case["probes"]:
        observation = {"kind": "python_probe", "id": probe["id"], "scope": probe["scope"]}
        if image is None:
            observation["status"] = "not_requested"
        else:
            try:
                observation.update(
                    docker_runner.execute(
                        snapshot,
                        probe["source_paths"],
                        (ROOT / probe["script"]).read_bytes(),
                        image["image_id"],
                    )
                )
            except (SnapshotError, OSError, ValueError) as error:
                observation.update(status="execution_unavailable", detail=str(error))
        row["observations"].append(observation)
    row["status"] = (
        "collected"
        if row["observations"]
        and all(o["status"] in {"ok", "not_requested"} for o in row["observations"])
        else "partial"
    )
    row["seconds"] = time.perf_counter() - started
    return row


def write_json(path: Path, value: dict):
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(value, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    temporary.replace(path)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    prep = commands.add_parser("prepare")
    prep.add_argument("--source", type=Path, default=ROOT / "data/fresh/gold.jsonl")
    prep.add_argument("--out", type=Path, required=True)
    prep.add_argument("--projects", type=int, default=3)
    prep.add_argument("--issues", type=int, default=2)
    prep.add_argument("--seed", type=int, default=37)
    prep.add_argument(
        "--probe-registry", type=Path, default=ROOT / "data/research/diagnostic-probes-v1.json"
    )
    run = commands.add_parser("run")
    run.add_argument(
        "--manifest", type=Path, default=ROOT / "data/research/diagnostic-natural-v1.json"
    )
    run.add_argument("--cache", type=Path, default=ROOT / ".cache/repos")
    run.add_argument("--out", type=Path, required=True)
    run.add_argument("--execute-probes", action="store_true")
    run.add_argument("--image", default="python:3.12-slim")
    run.add_argument("--plan-only", action="store_true")
    args = parser.parse_args(argv)
    if args.command == "prepare":
        raw = args.source.read_bytes()
        manifest = prepare(
            [json.loads(line) for line in raw.splitlines()],
            projects=args.projects,
            issues=args.issues,
            seed=args.seed,
        )
        registry = json.loads(args.probe_registry.read_bytes())
        for case in manifest["cases"]:
            case["probes"] = [
                p | {"script_sha256": digest((ROOT / p["script"]).read_bytes())}
                for p in registry.get(case["id"], [])
            ]
        manifest["source_sha256"] = digest(raw)
        manifest["probe_registry_sha256"] = digest(args.probe_registry.read_bytes())
        validate(manifest)
        args.out.parent.mkdir(parents=True, exist_ok=True)
        with args.out.open("x", encoding="utf-8", newline="\n") as stream:
            stream.write(json.dumps(manifest, indent=2) + "\n")
        print(
            f"Prepared {len(manifest['cases'])} natural issue rows without gold labels: {args.out}"
        )
        return 0
    manifest = json.loads(args.manifest.read_bytes())
    validate(manifest)
    cases = {c["id"]: c for c in manifest["cases"]}
    image = docker_runner.resolve_image(args.image) if args.execute_probes else None
    recipe = {
        "schema": "diagnostic-natural-collection-v1",
        "scope": SCOPE,
        "manifest_sha256": digest(args.manifest.read_bytes()),
        "sources": source_hashes(ROOT, ["scripts/diagnostic_repositories.py"]),
        "python": sys.version,
        "platform": platform.platform(),
        "cache": str(args.cache.resolve()),
        "docker": image,
    }
    plan = make_plan(list(cases), cases, recipe, manifest["seed"])
    target = args.out / "observations.jsonl"
    identity, done = bind_run(target, plan)
    if args.plan_only:
        print(f"Frozen {len(cases)} cases; no source collection or probe execution")
        return 0
    for case_id in plan["ids"]:
        if case_id in done:
            continue
        row = collect(cases[case_id], args.cache, image)
        row["execution_manifest_sha256"] = identity
        with target.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(row, allow_nan=False) + "\n")
        print(f"{case_id}: {row['status']}")
    rows = [json.loads(line) for line in target.read_text(encoding="utf-8").splitlines()]
    summary = {
        "schema": "diagnostic-natural-summary-v1",
        "scope": SCOPE,
        "execution_manifest_sha256": identity,
        "observations_sha256": digest(target.read_bytes()),
        "cases": len(rows),
        "case_statuses": dict(Counter(r["status"] for r in rows)),
        "observation_statuses": dict(
            Counter(f"{o['kind']}:{o['status']}" for r in rows for o in r["observations"])
        ),
        "seconds": sum(r["seconds"] for r in rows),
        "training_eligible": False,
        "remaining": "Independent task validation, reproduction checks, hypothesis generation and action-value labels are required before training.",
    }
    write_json(args.out / "summary.json", summary)
    print(json.dumps(summary, indent=2))
    return int(any(r["status"] != "collected" for r in rows))


if __name__ == "__main__":
    raise SystemExit(main())
