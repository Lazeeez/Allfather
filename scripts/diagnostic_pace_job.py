"""Use node-local storage for all active work; reserve a small persistent return before download."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tarfile
import tempfile
import time
from pathlib import Path, PurePosixPath

RETURN_LIMIT = 8 * 2**20
RETURN_FILES = re.compile(
    r"(?:download|generations\.execution|summary|job)\.json|generations\.jsonl|responses\.jsonl|proposals\.jsonl|setup-[0-9]+\.json"
)


def copy_package(source: Path, target: Path) -> None:
    manifest = (source / "FILES.sha256").read_bytes()
    entries = manifest.decode("utf-8").splitlines()
    if not 1 <= len(entries) <= 2048:
        raise ValueError("unexpected package manifest size")
    files, total = {}, 0
    for line in entries:
        match = re.fullmatch(r"([0-9a-f]{64})  (.+)", line)
        if not match:
            raise ValueError("invalid package checksum entry")
        expected, name = match.groups()
        path = PurePosixPath(name)
        if (
            path.is_absolute()
            or path.as_posix() != name
            or ".." in path.parts
            or any(c in name for c in "\\:\r\n")
            or name in files
            or name == "FILES.sha256"
        ):
            raise ValueError("unsafe or duplicate package entry")
        item = source.joinpath(*path.parts)
        if (
            any(p.is_symlink() for p in [item, *item.parents])
            or not item.is_file()
            or item.stat().st_size > 4 * 2**20
        ):
            raise ValueError("package entry is not a bounded regular file")
        raw = item.read_bytes()
        total += len(raw)
        if total > 64 * 2**20 or hashlib.sha256(raw).hexdigest() != expected:
            raise ValueError("package size or checksum differs")
        files[name] = raw
    if (
        not {
            "PACKAGE.json",
            "inputs/teacher-tasks.jsonl",
            "scripts/diagnostic_stage_teacher.py",
            "scripts/diagnostic_teacher.py",
            "scripts/diagnostic_proposals.py",
        }
        <= files.keys()
    ):
        raise ValueError("required package files missing")
    target.mkdir()
    for name, raw in files.items():
        path = target / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw)
    (target / "FILES.sha256").write_bytes(manifest)


def reserve_return(directory: Path, job_id: str) -> tuple[Path, Path, Path, Path]:
    directory.mkdir(parents=True, exist_ok=True)
    final = directory / f"teacher-{job_id}-return.tar.gz"
    sidecar = directory / (final.name + ".sha256")
    if final.exists() or sidecar.exists():
        raise FileExistsError("return already exists; never overwrite an earlier job")
    reserved = []
    try:
        for size in (RETURN_LIMIT, 64 + 2 + len(final.name) + 1):
            fd, name = tempfile.mkstemp(
                prefix=f".teacher-{job_id}-", suffix=".reserved", dir=directory
            )
            path = Path(name)
            reserved.append(path)
            with os.fdopen(fd, "wb") as stream:
                # Actual writes, not sparse truncation or filesystem-wide free-space estimates.
                chunk = b"\0" * min(size, 2**20)
                remaining = size
                while remaining:
                    data = chunk[:remaining]
                    stream.write(data)
                    remaining -= len(data)
                stream.flush()
                os.fsync(stream.fileno())
        return reserved[0], reserved[1], final, sidecar
    except BaseException:
        for path in reserved:
            path.unlink(missing_ok=True)
        raise


def local_environment(workspace: Path) -> dict[str, str]:
    root = str(workspace)
    env = dict(os.environ)
    env.update(
        {
            "PYTHONUTF8": "1",
            "PYTHONUNBUFFERED": "1",
            "PYTHONDONTWRITEBYTECODE": "1",
            "HF_HUB_DISABLE_TELEMETRY": "1",
            "HF_HUB_DISABLE_IMPLICIT_TOKEN": "1",
            "OMP_NUM_THREADS": os.getenv("SLURM_CPUS_PER_TASK", "4"),
            "HF_HOME": root + "/huggingface",
            "HF_HUB_CACHE": root + "/huggingface/hub",
            "HUGGINGFACE_HUB_CACHE": root + "/huggingface/hub",
            "TRANSFORMERS_CACHE": root + "/huggingface/hub",
            "HF_XET_CACHE": root + "/huggingface/xet",
            "HF_ASSETS_CACHE": root + "/huggingface/assets",
            "XDG_CACHE_HOME": root + "/cache",
            "TORCH_HOME": root + "/torch",
            "TORCH_EXTENSIONS_DIR": root + "/torch-extensions",
            "CUDA_CACHE_PATH": root + "/cuda",
            "TRITON_CACHE_DIR": root + "/triton",
            "NUMBA_CACHE_DIR": root + "/numba",
            "MPLCONFIGDIR": root + "/matplotlib",
            "PIP_CACHE_DIR": root + "/pip",
            "UV_CACHE_DIR": root + "/uv",
            "TMPDIR": root + "/tmp",
            "TMP": root + "/tmp",
            "TEMP": root + "/tmp",
            "HF_HUB_OFFLINE": "0",
            "TRANSFORMERS_OFFLINE": "0",
        }
    )
    (workspace / "tmp").mkdir()
    return env


def run_stage(command: list[str], cwd: Path, env: dict, log) -> int:
    process = subprocess.Popen(
        command, cwd=cwd, env=env, stdout=log, stderr=subprocess.STDOUT, start_new_session=True
    )
    try:
        return process.wait()
    except BaseException:
        if process.poll() is None:
            if os.name == "posix":
                os.killpg(process.pid, signal.SIGTERM)
            else:
                process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                if os.name == "posix":
                    os.killpg(process.pid, signal.SIGKILL)
                else:
                    process.kill()
                process.wait()
        raise


def bundle(package: Path, run: Path, log: Path, destination: Path) -> None:
    paths = [package / "PACKAGE.json", package / "FILES.sha256", log]
    for path in sorted(run.iterdir()):
        if not path.is_file() or path.is_symlink() or not RETURN_FILES.fullmatch(path.name):
            raise ValueError("unexpected returned artifact")
        paths.append(path)
    if sum(p.stat().st_size for p in paths) > 32 * 2**20:
        raise ValueError("raw return artifacts exceed 32 MiB")
    with tarfile.open(destination, "w:gz") as archive:
        archive.add(run, arcname=run.relative_to(package).as_posix(), recursive=False)
        for path in paths:
            archive.add(path, arcname=path.relative_to(package).as_posix(), recursive=False)
    if destination.stat().st_size > RETURN_LIMIT:
        raise ValueError("compressed return exceeds reserved 8 MiB")


def publish(archive: Path, reservation: tuple[Path, Path, Path, Path]) -> str:
    reserved, checksum_reserved, final, sidecar = reservation
    raw = archive.read_bytes()
    if len(raw) > RETURN_LIMIT:
        raise ValueError("return exceeds reserved size")
    identity = hashlib.sha256(raw).hexdigest()
    for target, content in (
        (reserved, raw),
        (checksum_reserved, f"{identity}  {final.name}\n".encode("ascii")),
    ):
        with target.open("r+b") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
            stream.truncate()
            os.fsync(stream.fileno())
    # Exclusive hard links preserve reserved bytes and refuse to overwrite prior evidence.
    os.link(reserved, final)
    os.link(checksum_reserved, sidecar)
    if hashlib.sha256(final.read_bytes()).hexdigest() != identity:
        raise OSError("published return failed read-back verification")
    reserved.unlink()
    checksum_reserved.unlink()
    return identity


def execute(package: Path, results: Path, job_id: str, *, local_root: Path = Path("/tmp")) -> int:
    if not re.fullmatch(r"[0-9]+", job_id):
        raise ValueError("numeric Slurm job ID required")
    reservation = reserve_return(results, job_id)
    try:
        workspace = Path(
            tempfile.mkdtemp(prefix=f"allfather-diagnostic-{job_id}-", dir=local_root)
        ).resolve()
    except BaseException:
        for path in reservation[:2]:
            path.unlink(missing_ok=True)
        raise
    print(f"Node-local workspace: {workspace}", flush=True)
    saved = False
    try:
        local_package = workspace / "package"
        copy_package(package, local_package)
        run = local_package / "runs" / f"teacher-{job_id}"
        run.mkdir(parents=True)
        log = local_package / "runs" / "logs" / f"teacher-{job_id}.log"
        log.parent.mkdir()
        env = local_environment(workspace)
        env["TEACHER_OUT"] = str(run)
        model = workspace / "model"
        stages = [
            (
                "stage",
                [
                    "scripts/diagnostic_stage_teacher.py",
                    "--model-dir",
                    str(model),
                    "--report",
                    str(run / "download.json"),
                ],
            ),
            (
                "teacher",
                [
                    "scripts/diagnostic_teacher.py",
                    "--tasks",
                    "inputs/teacher-tasks.jsonl",
                    "--model-dir",
                    str(model),
                    "--model-name",
                    "Qwen/Qwen2.5-Coder-7B-Instruct",
                    "--out",
                    str(run),
                ],
            ),
            (
                "ingest",
                [
                    "scripts/diagnostic_proposals.py",
                    "ingest",
                    "--tasks",
                    "inputs/teacher-tasks.jsonl",
                    "--responses",
                    str(run / "responses.jsonl"),
                    "--out",
                    str(run / "proposals.jsonl"),
                ],
            ),
        ]
        status = {
            "schema": "diagnostic-node-local-job-v1",
            "job_id": job_id,
            "stages": [],
            "exit_code": 1,
            "workspace": str(workspace),
            "results_directory": str(results),
            "training_eligible": False,
        }
        try:
            with log.open("wb") as stream:
                for name, args in stages:
                    if name != "stage":
                        env.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1")
                    print(f"Starting {name}; detailed log stays in node-local /tmp", flush=True)
                    tick = time.perf_counter()
                    code = run_stage([sys.executable, *args], local_package, env, stream)
                    status["stages"].append(
                        {"name": name, "exit_code": code, "seconds": time.perf_counter() - tick}
                    )
                    status["exit_code"] = code if code >= 0 else 128 - code
                    if code:
                        break
        except BaseException as error:
            status.update(
                exit_code=getattr(error, "exit_code", 1),
                error_type=type(error).__name__,
                detail=str(error),
            )
        (run / "job.json").write_bytes((json.dumps(status, indent=2) + "\n").encode())
        archive = workspace / f"teacher-{job_id}-return.tar.gz"
        bundle(local_package, run, log, archive)
        identity = publish(archive, reservation)
        saved = True
        print(
            f"Saved return: {reservation[2]}\nSHA256: {identity}\nJob exit code: {status['exit_code']}",
            flush=True,
        )
        return status["exit_code"]
    finally:
        if saved:
            if (
                workspace.parent != local_root.resolve()
                or not workspace.name.startswith(f"allfather-diagnostic-{job_id}-")
                or workspace.is_symlink()
            ):
                raise ValueError("refusing cleanup outside the owned node-local directory")
            shutil.rmtree(workspace)
        else:
            print(
                f"Return not published; recovery workspace retained at {workspace}. Node-local retention is not guaranteed after allocation ends.",
                file=sys.stderr,
                flush=True,
            )
            for path in reservation[:2]:
                path.unlink(missing_ok=True)


class JobInterrupted(Exception):
    def __init__(self, number):
        self.exit_code = 128 + number
        super().__init__(f"received signal {number}")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    parser.add_argument("--results", type=Path, default=Path.home() / "diagnostic-results")
    args = parser.parse_args(argv)
    if sys.platform != "linux" or not os.getenv("SLURM_JOB_ID"):
        raise RuntimeError("run inside a Linux Slurm compute allocation")
    results = args.results.expanduser().resolve()
    if results.is_relative_to(Path("/tmp").resolve()):
        raise ValueError("final results need a persistent directory outside node-local /tmp")

    def interrupted(number, frame):
        raise JobInterrupted(number)

    for number in (signal.SIGTERM, signal.SIGINT):
        signal.signal(number, interrupted)
    return execute(args.package.resolve(), results, os.environ["SLURM_JOB_ID"])


if __name__ == "__main__":
    raise SystemExit(main())
