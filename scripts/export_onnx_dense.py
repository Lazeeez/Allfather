"""Export and INT8-quantize a HuggingFace code embedding model to ONNX for Allfather.

Produces a self-contained directory containing `model_int8.onnx` (or `model.onnx`) and
`tokenizer.json` ready for zero-PyTorch CPU/DirectML/CoreML inference via:
    export ALLFATHER_ONNX_MODEL=<out_dir>
    allfather locate "bug report"

Requires optional dependencies: `pip install 'allfather[dense,onnx]' optimum[onnxruntime]`
(or plain `torch` + `transformers` + `onnxruntime` for direct `torch.onnx.export`).
"""

from __future__ import annotations

import argparse
import shutil
from pathlib import Path


def export_onnx_model(
    model_id: str,
    out_dir: Path,
    *,
    quantize_int8: bool = True,
    opset: int = 17,
    max_length: int = 256,
) -> Path:
    import torch
    from transformers import AutoModel, AutoTokenizer

    out_dir.mkdir(parents=True, exist_ok=True)
    tok = AutoTokenizer.from_pretrained(model_id, trust_remote_code=True)
    tok.save_pretrained(str(out_dir))

    model = AutoModel.from_pretrained(model_id, trust_remote_code=True)
    model.eval()

    sample = tok(
        ["def verify_token(tok: str) -> bool: return len(tok) > 10"],
        return_tensors="pt",
        padding="max_length",
        truncation=True,
        max_length=min(32, max_length),
    )
    input_ids = sample["input_ids"]
    attention_mask = sample["attention_mask"]

    fp32_path = out_dir / "model_fp32.onnx"
    with torch.no_grad():
        torch.onnx.export(
            model,
            (input_ids, attention_mask),
            str(fp32_path),
            input_names=["input_ids", "attention_mask"],
            output_names=["last_hidden_state"],
            dynamic_axes={
                "input_ids": {0: "batch", 1: "seq"},
                "attention_mask": {0: "batch", 1: "seq"},
                "last_hidden_state": {0: "batch", 1: "seq"},
            },
            opset_version=opset,
            do_constant_folding=True,
        )

    final_path = out_dir / "model.onnx"
    if quantize_int8:
        from onnxruntime.quantization import QuantType, quantize_dynamic

        quantize_dynamic(
            model_input=str(fp32_path),
            model_output=str(final_path),
            weight_type=QuantType.QUInt8,
        )
        fp32_path.unlink(missing_ok=True)
    else:
        shutil.move(str(fp32_path), str(final_path))
    return final_path


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "--model",
        default="BAAI/bge-small-en-v1.5",
        help="HuggingFace model ID (e.g. BAAI/bge-small-en-v1.5, jinaai/jina-embeddings-v2-small-en)",
    )
    ap.add_argument(
        "--out",
        type=Path,
        default=Path.home() / ".cache" / "allfather" / "onnx-dense",
        help="Output directory for model.onnx + tokenizer.json",
    )
    ap.add_argument("--fp32", action="store_true", help="Skip INT8 dynamic quantization")
    ap.add_argument("--opset", type=int, default=17)
    args = ap.parse_args()

    out = export_onnx_model(
        args.model,
        args.out,
        quantize_int8=not args.fp32,
        opset=args.opset,
    )
    size_mb = out.stat().st_size / (1024 * 1024)
    print(f"Exported ONNX model ({size_mb:.1f} MB) -> {out}")
    print(f"Enable in Allfather: export ALLFATHER_ONNX_MODEL={args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
