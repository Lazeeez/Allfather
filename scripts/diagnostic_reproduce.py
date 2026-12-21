"""Validate declared component reproductions with controls; never emit training labels."""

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

from allfather.diagnosis import docker_runner  # noqa: E402
from allfather.diagnosis.delegation import SOURCE as DELEGATION_PATH  # noqa: E402
from allfather.diagnosis.delegation import verify_delegation  # noqa: E402
from allfather.diagnosis.dispatch import SOURCE as DISPATCH_PATH  # noqa: E402
from allfather.diagnosis.dispatch import verify_dispatch  # noqa: E402
from allfather.diagnosis.pairing import POOL_PATH, SESSION_PATH, verify_pairing  # noqa: E402
from allfather.diagnosis.reproduction import verify_encoding  # noqa: E402
from allfather.diagnosis.snapshot import Snapshot, SnapshotError, safe_path  # noqa: E402
from allfather.diagnosis.title_routing import SOURCE as TITLE_PATH  # noqa: E402
from allfather.diagnosis.title_routing import verify_title_routing  # noqa: E402
from allfather.eval.execution import bind_run, digest, make_plan, source_hashes  # noqa: E402
from scripts.diagnostic_repositories import validate, write_json  # noqa: E402

SCOPE = "Exploratory component reproduction with authored fixtures/repairs; not full-application reproduction or training labels."
ENCODING_PATH = "machine-learning/immich_ml/models/clip/textual.py"
SOURCE_PATHS = {
    "hermes-title-routing-v1": {TITLE_PATH},
    "ragflow-manual-dispatch-v1": {DISPATCH_PATH},
    "hermes-delegation-wiring-v1": {DELEGATION_PATH},
    "immich-encoding-component-v1": {ENCODING_PATH},
    "immich-rknn-pairing-component-v1": {POOL_PATH, SESSION_PATH},
}


def load_registry(path: Path, cases: dict) -> dict:
    registry = json.loads(path.read_bytes())
    if registry["schema"] != "diagnostic-component-reproductions-v1":
        raise ValueError("invalid reproduction registry")
    entries = registry["cases"]
    if not entries or not set(entries).issubset(cases):
        raise ValueError("reproduction case is outside the public manifest")
    for case_id, entry in entries.items():
        if set(entry) != {
            "base_commit",
            "script",
            "script_sha256",
            "source_paths",
            "verifier",
            "scope",
        }:
            raise ValueError("invalid reproduction declaration")
        if entry["base_commit"] != cases[case_id]["base_commit"]:
            raise ValueError("reproduction commit differs from public case")
        if entry["verifier"] not in SOURCE_PATHS:
            raise ValueError("unknown reproduction verifier")
        safe_path(entry["script"])
        script = ROOT / entry["script"]
        if not script.resolve().is_relative_to(ROOT) or any(
            p.is_symlink() for p in [script, *script.parents]
        ):
            raise ValueError("reproduction script must be in this repository")
        if digest(script.read_bytes()) != entry["script_sha256"]:
            raise ValueError("reproduction script changed; update the registry and use a new run")
        expected = SOURCE_PATHS[entry["verifier"]]
        if set(entry["source_paths"]) != expected or len(entry["source_paths"]) != len(expected):
            raise ValueError("reproduction requires its exact declared source file set")
        for source in entry["source_paths"]:
            safe_path(source)
    return entries


def collect(case: dict, entry: dict | None, cache: Path, image: dict) -> dict:
    tick = time.perf_counter()
    row = {
        "schema": "diagnostic-component-result-v1",
        "id": case["id"],
        "scope": SCOPE,
        "training_eligible": False,
    }
    if entry is None:
        return row | {"status": "not_implemented", "seconds": 0}
    try:
        snapshot = Snapshot(cache / (case["repo"].replace("/", "__") + ".git"), case["base_commit"])
        execution = docker_runner.execute(
            snapshot,
            entry["source_paths"],
            (ROOT / entry["script"]).read_bytes(),
            image["image_id"],
        )
        row["execution"] = execution
        if execution["status"] != "ok":
            row["status"] = "execution_failed"
        else:
            try:
                hashes = {f["path"]: f["sha256"] for f in execution["snapshot"]["files"]}
                if entry["verifier"] == "immich-encoding-component-v1":
                    row["verification"] = verify_encoding(
                        execution["observation"], hashes[ENCODING_PATH]
                    )
                elif entry["verifier"] == "immich-rknn-pairing-component-v1":
                    row["verification"] = verify_pairing(execution["observation"], hashes)
                elif entry["verifier"] == "hermes-delegation-wiring-v1":
                    row["verification"] = verify_delegation(
                        execution["observation"], hashes[DELEGATION_PATH]
                    )
                elif entry["verifier"] == "ragflow-manual-dispatch-v1":
                    row["verification"] = verify_dispatch(
                        execution["observation"], hashes[DISPATCH_PATH]
                    )
                elif entry["verifier"] == "hermes-title-routing-v1":
                    row["verification"] = verify_title_routing(
                        execution["observation"], hashes[TITLE_PATH]
                    )
                else:
                    raise ValueError("unknown reproduction verifier")
                row["status"] = row["verification"]["status"]
            except (KeyError, TypeError, ValueError, LookupError) as error:
                row.update(status="invalid_evidence", detail=str(error))
    except (SnapshotError, OSError, ValueError) as error:
        row.update(status="setup_failed", detail=str(error))
    return row | {"seconds": time.perf_counter() - tick}


def summarize(rows: list[dict], identity: str, raw: bytes) -> dict:
    counts = Counter(row["status"] for row in rows)
    return {
        "schema": "diagnostic-component-summary-v1",
        "scope": SCOPE,
        "execution_manifest_sha256": identity,
        "results_sha256": digest(raw),
        "cases": len(rows),
        "case_statuses": dict(counts),
        "implemented_cases": len(rows) - counts["not_implemented"],
        "component_reproduced": counts["component_reproduced"],
        "component_wiring_reproduced": counts["component_wiring_reproduced"],
        "full_application_reproduced": 0,
        "seconds": sum(r["seconds"] for r in rows),
        "training_eligible": False,
        "remaining": "Full application/user-fixture validation, remaining cases, independent review and competing hypotheses before training labels.",
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--manifest", type=Path, default=ROOT / "data/research/diagnostic-natural-v1.json"
    )
    parser.add_argument(
        "--registry", type=Path, default=ROOT / "data/research/diagnostic-reproductions-v1.json"
    )
    parser.add_argument("--cache", type=Path, default=ROOT / ".cache/repos")
    parser.add_argument("--image", default="python:3.12-slim")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--plan-only", action="store_true")
    args = parser.parse_args(argv)
    manifest = json.loads(args.manifest.read_bytes())
    validate(manifest)
    cases = {c["id"]: c for c in manifest["cases"]}
    entries = load_registry(args.registry, cases)
    image = docker_runner.resolve_image(args.image)
    recipe = {
        "schema": "diagnostic-component-collection-v1",
        "scope": SCOPE,
        "public_manifest_sha256": digest(args.manifest.read_bytes()),
        "private_registry_sha256": digest(args.registry.read_bytes()),
        "sources": source_hashes(
            ROOT, ["scripts/diagnostic_reproduce.py", "scripts/diagnostic_repositories.py"]
        ),
        "python": sys.version,
        "platform": platform.platform(),
        "cache": str(args.cache.resolve()),
        "docker": image,
    }
    plan = make_plan(list(cases), cases, recipe, manifest["seed"])
    target = args.out / "reproductions.jsonl"
    identity, done = bind_run(target, plan)
    if args.plan_only:
        print(
            f"Frozen {len(cases)} cases, {len(entries)} implemented; preflight only, no execution"
        )
        return 0
    for case_id in plan["ids"]:
        if case_id in done:
            continue
        row = collect(cases[case_id], entries.get(case_id), args.cache, image)
        row["execution_manifest_sha256"] = identity
        with target.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(row, allow_nan=False) + "\n")
        print(f"{case_id}: {row['status']}")
    raw = target.read_bytes()
    rows = [json.loads(line) for line in raw.splitlines()]
    summary = summarize(rows, identity, raw)
    write_json(args.out / "summary.json", summary)
    print(json.dumps(summary, indent=2))
    return int(
        any(
            r["status"]
            not in {"not_implemented", "component_reproduced", "component_wiring_reproduced"}
            for r in rows
        )
    )


if __name__ == "__main__":
    raise SystemExit(main())
