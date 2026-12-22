#!/usr/bin/env bash
#SBATCH --job-name=allfather-listwise
#SBATCH --gres=gpu:h100:1
#SBATCH --cpus-per-task=8
#SBATCH --mem=128G
#SBATCH --time=07:30:00
#SBATCH --output=runs/listwise_%j.log
# PACE Stage-4 Listwise Call-Graph Cluster Reranker on vLLM (node-local $TMPDIR).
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
OUT_DIR="${OUT_DIR:-$HOME/pace-results/listwise-${SLURM_JOB_ID:-local}}"
WORK="${TMPDIR:-/tmp}/allfather-listwise-${SLURM_JOB_ID:-$$}"
mkdir -p "$OUT_DIR" "$WORK/out"

export HF_CLI="$(command -v "$REPO/.venv/bin/hf" || command -v "$VLLM_ENV/bin/hf" || command -v hf)"
. "$REPO/cluster/stage_models.sh"
nvidia-smi -L
stage_models "$MODEL"

PORT=$((21000 + ${SLURM_JOB_ID:-$$} % 10000))
VLLM_LOG="$WORK/vllm.log"
"$VLLM_ENV/bin/vllm" serve "$MODEL" ${REVISION:+--revision "$REVISION"} \
  --tensor-parallel-size "${GPUS:-1}" --max-model-len "${CONTEXT:-32768}" \
  --gpu-memory-utilization 0.92 \
  --served-model-name "$MODEL" --host 127.0.0.1 --port "$PORT" > "$VLLM_LOG" 2>&1 &
SERVER=$!
cleanup() {
  kill "$SERVER" 2>/dev/null || true
  cp -f "$WORK/out/summary.json" "$OUT_DIR/" 2>/dev/null || true
  cp -f "$WORK/out/predictions.jsonl" "$OUT_DIR/" 2>/dev/null || true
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

cd "$REPO"
"$REPO/.venv/bin/python" scripts/pace_listwise_eval.py \
  --gold "${GOLD:-$REPO/data/fresh-full/gold.jsonl}" \
  --out "$WORK/out" \
  --work-dir "$WORK" \
  --model "$MODEL" \
  --base-url "http://127.0.0.1:$PORT/v1" \
  --limit "${LIMIT:-0}"
