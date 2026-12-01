"""Stage the pinned pilot teacher on a PACE compute node, then use offline inference."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import time
from pathlib import Path

MODEL = "Qwen/Qwen2.5-Coder-7B-Instruct"
REVISION = "c03e6d358207e414f1eca0bb1891e29f1db0e242"
FILES = [
    "config.json",
    "generation_config.json",
    "merges.txt",
    "model.safetensors.index.json",
    "tokenizer.json",
    "tokenizer_config.json",
    "vocab.json",
    *[f"model-{i:05d}-of-00004.safetensors" for i in range(1, 5)],
]


def stage(directory: Path, report: Path, download) -> None:
    """Exact files/revision; no cached credentials or remote Python code are needed."""
    directory.mkdir(parents=True, exist_ok=True)
    if shutil.disk_usage(directory).free < 25 * 2**30:
        raise ValueError("teacher staging needs at least 25 GiB free on node-local storage")
    report.parent.mkdir(parents=True, exist_ok=True)
    started = time.perf_counter()
    record = {"model": MODEL, "revision": REVISION, "files": FILES, "status": "started"}
    with report.open("x", encoding="utf-8") as stream:
        json.dump(record, stream, indent=2)
    try:
        download(
            repo_id=MODEL,
            revision=REVISION,
            local_dir=str(directory),
            allow_patterns=FILES,
            token=False,
            max_workers=4,
        )
        missing = [name for name in FILES if not (directory / name).is_file()]
        if missing:
            raise ValueError(f"incomplete pinned download: {missing}")
        record.update(status="complete", bytes=sum((directory / f).stat().st_size for f in FILES))
    except Exception as error:
        record.update(status="failed", error_type=type(error).__name__)
        raise
    finally:
        record["seconds"] = time.perf_counter() - started
        report.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model-dir", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    if not os.getenv("SLURM_JOB_ID"):
        parser.error("download only inside an allocated compute-node job")
    directory = args.model_dir.resolve()
    if not directory.is_relative_to(Path("/tmp").resolve()):
        parser.error("model directory must be under compute-node /tmp")
    import torch
    from huggingface_hub import snapshot_download

    if not torch.cuda.is_available():
        raise RuntimeError("allocated CUDA GPU unavailable; stopping before model download")
    stage(directory, args.report, snapshot_download)


if __name__ == "__main__":
    main()
