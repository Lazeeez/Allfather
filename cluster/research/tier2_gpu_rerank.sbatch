#!/usr/bin/env bash
#SBATCH --job-name=allfather-tier2-gpu
#SBATCH --gres=gpu:l40s:1
#SBATCH --cpus-per-task=8
#SBATCH --mem=48G
#SBATCH --time=02:00:00
#SBATCH --output=runs/tier2_gpu_%j.log
# PACE Full-Cascade Tier-2 Benchmark (Tree-sitter C++/C#/Ruby/PHP AST + Multi-View +
# LambdaMART + Stage-3 Multilingual Qwen3-Reranker-0.6B LoRA + Cluster Expansion).
# Fits on any single GPU (L40S / A40 / A100 / H100 / H200) and finishes in ~10 minutes.
set -euo pipefail

REPO="${REPO:-${SLURM_SUBMIT_DIR:-$(pwd)}}"
[ -f "$REPO/cluster/site.env" ] && set -a && . "$REPO/cluster/site.env" && set +a
export HF_TOKEN_PATH="$HOME/.cache/huggingface/token" PYTHONUTF8=1
OUT_DIR="${OUT_DIR:-$HOME/pace-results/tier2-gpu-${SLURM_JOB_ID:-local}}"
WORK="${TMPDIR:-/tmp}/allfather-tier2-gpu-${SLURM_JOB_ID:-$$}"
mkdir -p "$OUT_DIR" "$WORK/out"

export HF_CLI="$(command -v "$REPO/.venv/bin/hf" || command -v hf)"
. "$REPO/cluster/stage_models.sh"
nvidia-smi -L
stage_models "jinaai/jina-code-embeddings-0.5b" "Qwen/Qwen3-Reranker-0.6B"

cleanup() {
  cp -f "$WORK/out/"*.json "$WORK/out/"*.jsonl "$OUT_DIR/" 2>/dev/null || true
  rm -rf "$WORK" "${HF_HOME:-}"
}
trap cleanup EXIT

cd "$REPO"
ADAPTER_ARG=()
[ -n "${RERANK_ADAPTER:-}" ] && [ -d "${RERANK_ADAPTER}" ] && ADAPTER_ARG=(--rerank-adapter "$RERANK_ADAPTER")

# Optional: if `allfather[languages]` is installed in .venv, Tier-2 uses full Tree-sitter AST!
"$REPO/.venv/bin/python" scripts/tier2_benchmark.py \
  --out "$WORK/out" \
  --work-dir "$WORK" \
  --per-repo "${PER_REPO:-12}" \
  --dense \
  --rerank \
  --rerank-depth "${RERANK_DEPTH:-80}" \
  --cluster \
  "${ADAPTER_ARG[@]}"
