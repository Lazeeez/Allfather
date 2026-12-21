"""Opt-in local Docker execution with fixed resource limits and immutable image IDs."""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import tempfile
import time
import uuid
from pathlib import Path

from allfather.diagnosis.execution import capture
from allfather.diagnosis.snapshot import Snapshot

IMAGE_ID = re.compile(r"sha256:[0-9a-f]{64}\Z")


def reject_constant(value: str):
    raise ValueError(f"nonfinite JSON constant: {value}")


def resolve_image(reference: str) -> dict:
    """Read-only preflight. Never pulls images or starts the engine."""
    if not reference or reference.startswith("-"):
        raise ValueError("an existing local image is required")
    context = capture(
        ["docker", "context", "inspect", "--format", "{{.Endpoints.docker.Host}}"], seconds=15
    )
    endpoint = context["output"].strip()
    if os.environ.get("DOCKER_HOST") and not os.environ.get("DOCKER_CONTEXT"):
        endpoint = os.environ["DOCKER_HOST"]
    if context["status"] != "ok" or not endpoint.startswith(("npipe://", "unix://")):
        raise RuntimeError(
            "a local Docker socket/context is required; remote endpoints are not supported"
        )
    engine = capture(["docker", "version", "--format", "{{.Server.Version}}"], seconds=15)
    if engine["status"] != "ok":
        raise RuntimeError("Docker is unavailable: " + engine["output"][-1000:])
    image = capture(["docker", "image", "inspect", "--format", "{{.Id}}", reference], seconds=15)
    image_id = image["output"].strip()
    if image["status"] != "ok" or not IMAGE_ID.fullmatch(image_id):
        raise RuntimeError("image is not cached locally; prepare it explicitly before collecting")
    return {"image_id": image_id, "engine_version": engine["output"].strip(), "endpoint": endpoint}


def command(image_id: str, name: str, source: Path, probes: Path) -> list[str]:
    if not IMAGE_ID.fullmatch(image_id):
        raise ValueError("execution requires an immutable local image ID")
    if not re.fullmatch(r"allfather-diagnostic-[0-9a-f]{32}", name):
        raise ValueError("unexpected container name")
    if any("," in str(p.resolve()) for p in (source, probes)):
        raise ValueError("Docker mount paths cannot contain commas")
    return [
        "docker",
        "run",
        "--name",
        name,
        "--pull=never",
        "--network=none",
        "--read-only",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        "--pids-limit=64",
        "--memory=512m",
        "--memory-swap=512m",
        "--cpus=1",
        "--user=65534:65534",
        "--log-driver=none",
        "--tmpfs",
        "/tmp:rw,nosuid,nodev,size=64m,mode=1777",
        "--mount",
        f"type=bind,source={source.resolve()},target=/repo,readonly",
        "--mount",
        f"type=bind,source={probes.resolve()},target=/probe,readonly",
        "--workdir=/repo",
        "--env=HOME=/tmp",
        "--entrypoint=python",
        image_id,
        "-I",
        "-B",
        "/probe/action.py",
    ]


def execute(
    snapshot: Snapshot,
    paths: list[str],
    script: bytes,
    image_id: str,
    *,
    seconds: float = 20,
    max_output_bytes: int = 16384,
) -> dict:
    if not math.isfinite(seconds) or seconds <= 0 or max_output_bytes < 1:
        raise ValueError("invalid execution limits")
    if len(script) > 65536:
        raise ValueError("diagnostic script exceeds 64 KiB")
    started = time.perf_counter()
    name = "allfather-diagnostic-" + uuid.uuid4().hex
    with tempfile.TemporaryDirectory(prefix="allfather-repository-probe-") as temporary:
        base = Path(temporary)
        source, probes = base / "source", base / "probe"
        materialized = snapshot.materialize(source, paths)
        probes.mkdir()
        (probes / "action.py").write_bytes(script)
        argv = command(image_id, name, source, probes)
        result = None
        try:
            result = capture(argv, seconds=seconds, max_bytes=max_output_bytes)
        finally:
            # Killing the docker client does not kill its container. Always remove this
            # invocation's uniquely named container, including on interruption/overflow.
            cleanup = capture(["docker", "rm", "--force", name], seconds=10, max_bytes=2048)
        assert result is not None
        result["cleanup"] = cleanup
        if cleanup["status"] != "ok":
            result["execution_status"] = result["status"]
            result["status"] = "cleanup_error"
        result["observation"] = None
        if result["status"] == "ok":
            try:
                parsed = json.loads(result["output"], parse_constant=reject_constant)
                if not isinstance(parsed, dict) or "observation" not in parsed:
                    raise ValueError("missing observation")
                result["observation"] = parsed["observation"]
            except ValueError:
                result["status"] = "invalid_observation"
    return {
        **result,
        "image_id": image_id,
        "snapshot": materialized,
        "script_sha256": hashlib.sha256(script).hexdigest(),
        "total_seconds": time.perf_counter() - started,
        "limits": {
            "process_seconds": seconds,
            "max_output_bytes": max_output_bytes,
            "memory_mb": 512,
            "cpus": 1,
            "pids": 64,
            "network": "none",
        },
    }
