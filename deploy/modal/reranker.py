import hashlib
from pathlib import Path

import modal

BASE = "Qwen/Qwen3-Reranker-0.6B"
BASE_REVISION = "e61197ed45024b0ed8a2d74b80b4d909f1255473"
ROOT = Path(__file__).resolve().parent.parent.parent
MEMBERS = {
    "six": (
        "ce_multi/A/foldall",
        "cfb03fda28c7aed89c9b397440fdc72eabb0c1d3c55dc168a6d2195aeb1fcd82",
    ),
}
MAX_TEXTS = 50
MAX_CHARS = 8000
DEFAULT_BATCH = 16


def download() -> None:
    from huggingface_hub import snapshot_download

    snapshot_download(BASE, revision=BASE_REVISION)


image = (
    modal.Image.debian_slim(python_version="3.11")
    .pip_install(
        "torch==2.14.0",
        "transformers==5.17.0",
        "peft==0.21.0",
        "accelerate==1.15.0",
        "safetensors==0.8.0",
        "huggingface-hub==1.33.0",
        "numpy==2.4.6",
        "fastapi[standard]",
    )
    .run_function(download)
    .env({"HF_HUB_OFFLINE": "1"})
    .add_local_file(ROOT / "src/allfather/rank/cross_encoder.py", "/root/cross_encoder.py")
)
for member, (folder, _) in MEMBERS.items():
    image = image.add_local_dir(ROOT / "models" / folder, f"/adapters/{member}")

app = modal.App("odin-reranker")


@app.cls(
    image=image,
    gpu=["L4", "A10G", "L40S"],
    scaledown_window=180,
    max_containers=2,
    timeout=120,
    enable_memory_snapshot=True,
    experimental_options={"enable_gpu_snapshot": True},
)
class Reranker:
    @modal.enter(snap=True)
    def load(self) -> None:
        from cross_encoder import CrossEncoder
        from huggingface_hub import snapshot_download

        base = snapshot_download(BASE, revision=BASE_REVISION)
        for member, (_, digest) in MEMBERS.items():
            weights = Path(f"/adapters/{member}/adapter_model.safetensors").read_bytes()
            if hashlib.sha256(weights).hexdigest() != digest:
                raise RuntimeError(
                    f"adapter {member} does not match the hash in deploy/modal/reranker.py"
                )
        self.members = [
            CrossEncoder(adapter=Path(f"/adapters/{m}"), base=base, batch=DEFAULT_BATCH)
            for m in MEMBERS
        ]
        for m in self.members:
            m.score("warm the kernels", ["def a():\n    pass", "def b():\n    return 1"])

    def _score_member(self, member, query: str, texts: list[str]) -> list[float]:
        import torch

        orig_batch = getattr(member, "batch", DEFAULT_BATCH)
        batch = orig_batch
        try:
            while True:
                member.batch = batch
                try:
                    return member.score(query, texts).tolist()
                except torch.cuda.OutOfMemoryError:
                    torch.cuda.empty_cache()
                    if batch <= 1:
                        raise
                    batch = max(1, batch // 2)
        finally:
            member.batch = orig_batch

    @modal.fastapi_endpoint(method="POST", requires_proxy_auth=True)
    def score(self, body: dict) -> dict:
        import torch
        from fastapi import HTTPException

        query, texts = body.get("query"), body.get("texts")
        valid = (
            isinstance(query, str)
            and 0 < len(query) <= MAX_CHARS
            and isinstance(texts, list)
            and 2 <= len(texts) <= MAX_TEXTS
            and all(isinstance(t, str) and len(t) <= MAX_CHARS for t in texts)
        )
        if not valid:
            raise HTTPException(
                400, "expected a query and 2 to 50 texts of at most 8000 characters"
            )
        try:
            return {"scores": [self._score_member(m, query, texts) for m in self.members]}
        except torch.cuda.OutOfMemoryError as err:
            torch.cuda.empty_cache()
            raise HTTPException(503, "GPU memory temporarily exhausted; please retry") from err
