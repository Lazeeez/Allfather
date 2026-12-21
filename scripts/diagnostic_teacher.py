"""Offline, single-GPU hypothesis generation from a local safetensors chat model.

No downloads, remote code, provider APIs, or execution of generated scripts. Use an
allocated compute node; --plan-only hashes assets and freezes tasks without loading weights.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import json
import math
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))

from allfather.eval.execution import bind_run, digest, make_plan, source_hashes  # noqa: E402
from scripts.diagnostic_proposals import json_bytes, load_rows, validate_response  # noqa: E402
from scripts.diagnostic_repositories import write_json  # noqa: E402


def assets(directory: Path) -> dict:
    files = sorted(
        p
        for p in directory.rglob("*")
        if p.is_file()
        and ".cache" not in p.relative_to(directory).parts
        and p.suffix in {".json", ".safetensors", ".model", ".txt", ".jinja"}
    )
    if (
        not (directory / "config.json").is_file()
        or not (directory / "tokenizer_config.json").is_file()
        or not any(p.suffix == ".safetensors" for p in files)
        or len(files) > 1000
    ):
        raise ValueError(
            "local model needs config, chat tokenizer and safetensors weights (at most 1000 asset files)"
        )
    hashes = {}
    for path in files:
        hashed = hashlib.sha256()
        with path.open("rb") as stream:
            while chunk := stream.read(2**20):
                hashed.update(chunk)
        hashes[path.relative_to(directory).as_posix()] = hashed.hexdigest()
    return hashes


def messages(task):
    if (
        task["schema"] != "diagnostic-teacher-request-v1"
        or digest(json_bytes(task["context"])) != task["context_sha256"]
    ):
        raise ValueError("invalid public teacher task")
    return [
        {"role": "system", "content": task["instructions"]},
        {
            "role": "user",
            "content": json.dumps(
                {
                    "id": task["id"],
                    "context_sha256": task["context_sha256"],
                    "public_context": task["context"],
                },
                ensure_ascii=False,
            ),
        },
    ]


def parse_completion(task, text, teacher):
    if len(text) > 200_000:
        raise ValueError("completion exceeds response bound")
    value = json.loads(text)
    if not isinstance(value, dict) or set(value) != {
        "id",
        "context_sha256",
        "hypotheses",
        "actions",
    }:
        raise ValueError("completion must be exactly the requested JSON object")
    response = value | {"teacher": teacher}
    validate_response(task, response)
    return response


def generate(task, tokenizer, model, torch, teacher, *, max_input, max_new, seconds):
    started = time.perf_counter()
    row = {"id": task["id"], "status": "generation_failed"}
    try:
        encoded = tokenizer.apply_chat_template(
            messages(task),
            tokenize=True,
            add_generation_prompt=True,
            return_tensors="pt",
            return_dict=True,
        )
        count = encoded["input_ids"].shape[-1]
        capacity = getattr(model.config, "max_position_embeddings", max_input + max_new)
        row["input_tokens"] = count
        if count > max_input or count + max_new > capacity:
            return row | {"status": "context_too_long", "seconds": time.perf_counter() - started}
        encoded = {key: value.to(model.device) for key, value in encoded.items()}
        torch.cuda.synchronize()
        with torch.inference_mode():
            result = model.generate(
                **encoded, do_sample=False, num_beams=1, max_new_tokens=max_new, max_time=seconds
            )
        torch.cuda.synchronize()
        generated = result[0, count:]
        text = tokenizer.decode(generated, skip_special_tokens=True)
        row.update(output_tokens=len(generated), completion=text)
        try:
            row["response"] = parse_completion(task, text, teacher)
            row["status"] = "ok"
        except (KeyError, TypeError, ValueError) as error:
            row.update(status="invalid_proposal", detail=str(error))
    except (RuntimeError, ValueError, TypeError) as error:
        row["detail"] = str(error)[:2000]
        torch.cuda.empty_cache()
    return row | {"seconds": time.perf_counter() - started}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tasks", type=Path, required=True)
    parser.add_argument("--model-dir", type=Path, required=True)
    parser.add_argument("--model-name", required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--max-input-tokens", type=int, default=12000)
    parser.add_argument("--max-new-tokens", type=int, default=4096)
    parser.add_argument("--generation-seconds", type=float, default=120)
    parser.add_argument("--plan-only", action="store_true")
    args = parser.parse_args(argv)
    if (
        not 1 <= args.max_input_tokens <= 32768
        or not 1 <= args.max_new_tokens <= 8192
        or not math.isfinite(args.generation_seconds)
        or args.generation_seconds <= 0
    ):
        parser.error("invalid token or time limits")
    if not args.model_name or len(args.model_name) > 200:
        parser.error("model name must be 1–200 characters")
    tasks = {r["id"]: r for r in load_rows(args.tasks)}
    for task in tasks.values():
        messages(task)
    prep_started = time.perf_counter()
    hashes = assets(args.model_dir)
    teacher = {"model": args.model_name, "revision": "sha256:" + digest(json_bytes(hashes))}
    recipe = {
        "schema": "diagnostic-teacher-run-v1",
        "tasks_sha256": digest(args.tasks.read_bytes()),
        "teacher": teacher,
        "assets": hashes,
        "sources": source_hashes(
            ROOT, ["scripts/diagnostic_teacher.py", "scripts/diagnostic_proposals.py"]
        ),
        "python": sys.version,
        "libraries": {name: importlib.metadata.version(name) for name in ("torch", "transformers")},
        "max_input_tokens": args.max_input_tokens,
        "max_new_tokens": args.max_new_tokens,
        "generation_seconds": args.generation_seconds,
        "decoding": "greedy",
        "seed": 37,
    }
    items = {
        k: {
            "repo": t["context"]["repo"],
            "base_commit": t["context"]["base_commit"],
            "text": t["context"]["issue"],
        }
        for k, t in tasks.items()
    }
    plan = make_plan(list(tasks), items, recipe, 37)
    target = args.out / "generations.jsonl"
    identity, done = bind_run(target, plan)
    if args.plan_only:
        print(f"Frozen {len(tasks)} tasks and {len(hashes)} local model assets; no model loaded")
        return 0
    os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1")
    if len(done) < len(tasks):
        import torch
        from transformers import AutoModelForCausalLM, AutoTokenizer

        if not torch.cuda.is_available():
            raise RuntimeError("an allocated CUDA GPU is required; no CPU or paid-service fallback")
        torch.manual_seed(37)
        tokenizer = AutoTokenizer.from_pretrained(
            str(args.model_dir), local_files_only=True, trust_remote_code=False
        )
        model = (
            AutoModelForCausalLM.from_pretrained(
                str(args.model_dir),
                dtype="auto",
                use_safetensors=True,
                local_files_only=True,
                trust_remote_code=False,
            )
            .to("cuda")
            .eval()
        )
        setup = {
            "execution_manifest_sha256": identity,
            "preparation_seconds": time.perf_counter() - prep_started,
            "device": torch.cuda.get_device_name(),
            "cuda_version": torch.version.cuda,
            "slurm_job_id": os.getenv("SLURM_JOB_ID"),
            "scope": "Asset hashing and model load for this invocation; generation timings are recorded per case.",
        }
        write_json(args.out / f"setup-{time.time_ns()}.json", setup)
        for case_id in plan["ids"]:
            if case_id in done:
                continue
            row = generate(
                tasks[case_id],
                tokenizer,
                model,
                torch,
                teacher,
                max_input=args.max_input_tokens,
                max_new=args.max_new_tokens,
                seconds=args.generation_seconds,
            ) | {"execution_manifest_sha256": identity}
            with target.open("a", encoding="utf-8") as stream:
                stream.write(json.dumps(row, allow_nan=False) + "\n")
            print(f"{case_id}: {row['status']}", flush=True)
    rows = load_rows(target)
    complete = len(rows) == len(tasks) and all(r["status"] == "ok" for r in rows)
    report = {
        "schema": "diagnostic-teacher-summary-v1",
        "execution_manifest_sha256": identity,
        "teacher": teacher,
        "cases": len(rows),
        "valid_proposals": sum(r["status"] == "ok" for r in rows),
        "generation_seconds": sum(r["seconds"] for r in rows),
        "generation_sha256": digest(target.read_bytes()),
        "training_eligible": False,
        "scope": "Unreviewed teacher suggestions, not executed diagnostics or validated labels. max_time is a soft generation limit; Slurm bounds the job.",
    }
    write_json(args.out / "summary.json", report)
    if complete:
        content = "".join(json.dumps(r["response"], allow_nan=False) + "\n" for r in rows)
        response_path = args.out / "responses.jsonl"
        if response_path.exists() and response_path.read_text(encoding="utf-8") != content:
            raise ValueError("existing response export differs from recorded generations")
        if not response_path.exists():
            response_path.write_text(content, encoding="utf-8")
    print(json.dumps(report, indent=2))
    return int(not complete)


if __name__ == "__main__":
    raise SystemExit(main())
