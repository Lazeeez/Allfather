"""Audit frozen release metadata against the pinned RAGFlow Python/dependency constraints.

Offline artifact availability only: no downloads, dependency resolution, installation or build.
Requires packaging, already present through the project's huggingface-hub dependency.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import json
import sys
import tomllib
from pathlib import Path

from packaging.requirements import Requirement
from packaging.specifiers import SpecifierSet
from packaging.tags import compatible_tags, cpython_tags
from packaging.utils import canonicalize_name, parse_wheel_filename
from packaging.version import Version

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from allfather.diagnosis.snapshot import Snapshot  # noqa: E402

COMMIT = "75363af54b54feda3b28395d3d53e3cf3946c2db"


def analyze(project: dict, metadata: dict) -> dict:
    info = metadata["info"]
    if canonicalize_name(info["name"]) != "editdistance" or Version(info["version"]) != Version(
        "0.8.1"
    ):
        raise ValueError("expected editdistance 0.8.1 release metadata")
    requirements = [Requirement(r) for r in project["project"]["dependencies"]]
    pins = [r for r in requirements if r.name == "editdistance"]
    if len(pins) != 1 or str(pins[0].specifier) != "==0.8.1" or pins[0].marker or pins[0].url:
        raise ValueError("pinned dependency precondition changed")
    project_python = SpecifierSet(project["project"]["requires-python"])
    release_python = SpecifierSet(info["requires_python"] or "")
    files, seen = [], set()
    for file in metadata["urls"]:
        filename = file["filename"]
        if filename in seen:
            raise ValueError("duplicate release filename")
        seen.add(filename)
        if file["packagetype"] == "bdist_wheel":
            name, version, _, tags = parse_wheel_filename(filename)
            if name != "editdistance" or version != Version("0.8.1"):
                raise ValueError("wheel belongs to another release")
        else:
            tags = set()
        files.append((file, tags))
    targets = []
    for version in ((3, 12), (3, 13)):
        interpreter = "cp" + "".join(map(str, version))
        python = ".".join(map(str, version))
        for platform in ("win_amd64", "win32", "win_arm64"):
            tags = set(
                cpython_tags(python_version=version, abis=[interpreter], platforms=[platform])
            )
            tags |= set(
                compatible_tags(
                    python_version=version, interpreter=interpreter, platforms=[platform]
                )
            )
            matches = [
                f["filename"]
                for f, wheel_tags in files
                if wheel_tags & tags
                and not f["yanked"]
                and python in SpecifierSet(f["requires_python"] or "")
                and python in release_python
            ]
            targets.append(
                {
                    "python": python,
                    "implementation": "CPython",
                    "platform": platform,
                    "project_python_allowed": python in project_python,
                    "release_python_allowed": python in release_python,
                    "compatible_non_yanked_wheels": sorted(matches),
                }
            )
    return {
        "schema": "diagnostic-dependency-artifact-audit-v1",
        "case_id": "infiniflow/ragflow#18132",
        "base_commit": COMMIT,
        "project_requires_python": str(project_python),
        "dependency": str(pins[0]),
        "release_requires_python": str(release_python),
        "release_file_count": len(files),
        "targets": targets,
        "source_distributions": [
            {"filename": f["filename"], "sha256": f["digests"]["sha256"], "yanked": f["yanked"]}
            for f, _ in files
            if f["packagetype"] == "sdist"
        ],
        "build_success": None,
        "root_cause_verified": False,
        "training_eligible": False,
        "scope": "Current frozen PyPI metadata and pinned project constraints, not historical index completeness or install/build reproduction. Standard CPython ABIs only; no free-threaded/debug build, custom index, Conda package, resolver or compiler evaluation. Missing wheels do not establish source incompatibility. A wheel for Python 3.12 does not make that interpreter valid for this project.",
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--metadata", type=Path, required=True)
    parser.add_argument("--cache", type=Path, default=ROOT / ".cache/repos")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    metadata_raw = args.metadata.read_bytes()
    if len(metadata_raw) > 4_000_000:
        raise ValueError("release metadata too large")
    snapshot = Snapshot(args.cache / "infiniflow__ragflow.git", COMMIT)
    project_raw = snapshot.read("pyproject.toml")
    report = analyze(tomllib.loads(project_raw.decode()), json.loads(metadata_raw))
    report["provenance"] = {
        "metadata_sha256": hashlib.sha256(metadata_raw).hexdigest(),
        "project_sha256": hashlib.sha256(project_raw).hexdigest(),
        "script_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "packaging_version": importlib.metadata.version("packaging"),
    }
    args.out.mkdir(parents=True, exist_ok=False)
    (args.out / "project.toml").write_bytes(project_raw)
    (args.out / "release.json").write_bytes(metadata_raw)
    (args.out / "audit.json").write_bytes((json.dumps(report, indent=2) + "\n").encode())
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
