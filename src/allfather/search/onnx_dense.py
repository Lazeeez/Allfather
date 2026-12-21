"""Optional ONNX Runtime dense code encoder for PyTorch-free local neural embeddings.

Install via `uv sync --extra onnx` (pulls `onnxruntime` without PyTorch/CUDA). Point at any
exported Hugging Face code-embedding directory containing `model.onnx` (or `model_quantized.onnx`)
and `tokenizer.json` via `ALLFATHER_ONNX_MODEL` or `--onnx-model`.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import numpy as np


def default_onnx_model_dir() -> Path | None:
    env = os.environ.get("ALLFATHER_ONNX_MODEL")
    if env:
        p = Path(env)
        return p if p.is_dir() else None
    return None


class OnnxDenseEncoder:
    """Mean-pooled, L2-normalized ONNX Runtime dense encoder (CPU / DirectML / CoreML)."""

    def __init__(
        self,
        model_dir: Path,
        *,
        max_length: int = 256,
        batch_size: int = 16,
        session: Any = None,
        tokenizer: Any = None,
    ) -> None:
        self.model_dir = Path(model_dir)
        self.max_length = max_length
        self.batch_size = batch_size
        if session is not None and tokenizer is not None:
            self._session = session
            self._tokenizer = tokenizer
            self._input_names = {i.name for i in session.get_inputs()}
            return

        import onnxruntime as ort  # type: ignore[import-not-found]
        from tokenizers import Tokenizer

        tok_path = self.model_dir / "tokenizer.json"
        if not tok_path.is_file():
            raise FileNotFoundError(f"Missing tokenizer.json in {self.model_dir}")
        onnx_path = next(
            (
                cand
                for cand in (
                    self.model_dir / "model_quantized.onnx",
                    self.model_dir / "model_int8.onnx",
                    self.model_dir / "model.onnx",
                )
                if cand.is_file()
            ),
            None,
        )
        if onnx_path is None:
            raise FileNotFoundError(f"No .onnx model file found in {self.model_dir}")

        tok = Tokenizer.from_file(str(tok_path))
        tok.enable_truncation(max_length=max_length)
        tok.enable_padding(pad_id=0, pad_token="[PAD]")
        self._tokenizer = tok

        available = set(ort.get_available_providers())
        preferred = [
            p
            for p in ("CUDAExecutionProvider", "DmlExecutionProvider", "CoreMLExecutionProvider")
            if p in available
        ]
        preferred.append("CPUExecutionProvider")
        self._session = ort.InferenceSession(str(onnx_path), providers=preferred)
        self._input_names = {i.name for i in self._session.get_inputs()}

    def encode(self, texts: list[str]) -> np.ndarray:
        if not texts:
            return np.zeros((0, 0), dtype=np.float32)
        order = sorted(range(len(texts)), key=lambda i: len(texts[i]))
        out: np.ndarray | None = None
        for start in range(0, len(order), self.batch_size):
            idxs = order[start : start + self.batch_size]
            encs = self._tokenizer.encode_batch([texts[i] for i in idxs])
            ids = np.array([e.ids for e in encs], dtype=np.int64)
            mask = np.array([e.attention_mask for e in encs], dtype=np.int64)
            feeds: dict[str, np.ndarray] = {"input_ids": ids, "attention_mask": mask}
            if "token_type_ids" in self._input_names:
                feeds["token_type_ids"] = np.zeros_like(ids)
            hidden = np.asarray(self._session.run(None, feeds)[0], dtype=np.float32)
            if hidden.ndim == 3:
                weights = mask[:, :, None].astype(np.float32)
                pooled = (hidden * weights).sum(axis=1) / np.maximum(weights.sum(axis=1), 1e-9)
            else:
                pooled = hidden
            norms = np.linalg.norm(pooled, axis=1, keepdims=True)
            pooled = np.divide(pooled, norms, out=np.zeros_like(pooled), where=norms > 0)
            if out is None:
                out = np.zeros((len(texts), pooled.shape[1]), dtype=np.float32)
            for row_i, orig_i in enumerate(idxs):
                out[orig_i] = pooled[row_i]
        return out if out is not None else np.zeros((0, 0), dtype=np.float32)
