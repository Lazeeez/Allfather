#!/usr/bin/env bash
#SBATCH --job-name=allfather-anchoring
#SBATCH --gres=gpu:h100:1
#SBATCH --cpus-per-task=8
#SBATCH --mem=128G
#SBATCH --time=07:30:00
#SBATCH --output=runs/anchoring_%j.log
# PACE ADR 0038 Track A: 4-condition Calibrated Localizer-as-Agent-Tool & Anchoring study.
set -euo pipefail

REPO="${REPO:-${SLURM_SUBMIT_DIR:-$(pwd)}}"
[ -f "$REPO/cluster/site.env" ] && set -a && . "$REPO/cluster/site.env" && set +a
export HF_TOKEN_PATH="$HOME/.cache/huggingface/token" PYTHONUTF8=1
VLLM_ENV="${VLLM_ENV:-$HOME/scratch/vllm-env}"
export PATH="$VLLM_ENV/bin:$PATH"
if command -v module >/dev/null 2>&1 && module load cuda >/dev/null 2>&1 && command -v nvcc >/dev/null; then
  export CUDA_HOME="$(dirname "$(dirname "$(command -v nvcc)")")"
fi
MODEL="${MODEL:-Qwen/Qwen3-Coder-30B-A3B-Instruct}"
PARSER="${PARSER:-qwen3_coder}"
OUT_DIR="${OUT_DIR:-$HOME/pace-results/anchoring-${SLURM_JOB_ID:-local}}"
WORK="${TMPDIR:-/tmp}/allfather-anchoring-${SLURM_JOB_ID:-$$}"
mkdir -p "$OUT_DIR" "$WORK/out"

export HF_CLI="$(command -v "$REPO/.venv/bin/hf" || command -v "$VLLM_ENV/bin/hf" || command -v hf)"
. "$REPO/cluster/stage_models.sh"
nvidia-smi -L
stage_models "$MODEL"

PORT=$((22000 + ${SLURM_JOB_ID:-$$} % 10000))
VLLM_LOG="$WORK/vllm.log"
"$VLLM_ENV/bin/vllm" serve "$MODEL" ${REVISION:+--revision "$REVISION"} \
  --tensor-parallel-size "${GPUS:-1}" --max-model-len "${CONTEXT:-65536}" \
  --gpu-memory-utilization 0.92 \
  --enable-auto-tool-choice --tool-call-parser "$PARSER" \
  --served-model-name "$MODEL" --host 127.0.0.1 --port "$PORT" > "$VLLM_LOG" 2>&1 &
SERVER=$!
cleanup() {
  kill "$SERVER" 2>/dev/null || true
  cp -f "$WORK/out/"*.json "$WORK/out/"*.jsonl "$OUT_DIR/" 2>/dev/null || true
  [ -f "$VLLM_LOG" ] && tail -n 300 "$VLLM_LOG" > "$OUT_DIR/vllm_tail.log" 2>/dev/null || true
  rm -rf "$WORK" "${HF_HOME:-}"
}
trap cleanup EXIT

for _ in $(seq 1 180); do
  curl -sf "http://127.0.0.1:$PORT/health" > /dev/null && break
  kill -0 "$SERVER" 2>/dev/null || { tail -40 "$VLLM_LOG"; exit 1; }
  sleep 10
done
curl -sf "http://127.0.0.1:$PORT/health" > /dev/null || { tail -40 "$VLLM_LOG"; exit 1; }

export OPEN_MODEL_URL="http://127.0.0.1:$PORT"
cd "$REPO"
"$REPO/.venv/bin/python" scripts/pace_anchoring_eval.py \
  --gold "${GOLD:-$REPO/data/fresh-full/gold.jsonl}" \
  --out "$WORK/out" \
  --work-dir "$WORK" \
  --model "$MODEL" \
  --limit "${LIMIT:-60}"
