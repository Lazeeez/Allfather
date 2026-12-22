#!/usr/bin/env bash
#SBATCH --job-name=allfather-univ-ce
#SBATCH --gres=gpu:l40s:1
#SBATCH --cpus-per-task=8
#SBATCH --mem=64G
#SBATCH --time=04:00:00
#SBATCH --output=runs/univ_ce_%j.log
# PACE Universal 11-Language Qwen3-Reranker LoRA Fine-Tuning + Held-Out Tier-2 Evaluation.
# Trains on strictly disjoint C++/C#/Ruby/PHP/Kotlin repos (+ optional Tier-1 data) on $TMPDIR.
set -euo pipefail

REPO="${REPO:-${SLURM_SUBMIT_DIR:-$(pwd)}}"
[ -f "$REPO/cluster/site.env" ] && set -a && . "$REPO/cluster/site.env" && set +a
export HF_TOKEN_PATH="$HOME/.cache/huggingface/token" PYTHONUTF8=1
BASE_MODEL="${BASE_MODEL:-Qwen/Qwen3-Reranker-0.6B}"
OUT_DIR="${OUT_DIR:-$HOME/pace-results/universal-ce-${SLURM_JOB_ID:-local}}"
WORK="${TMPDIR:-/tmp}/allfather-univ-ce-${SLURM_JOB_ID:-$$}"
mkdir -p "$OUT_DIR" "$WORK/out"

export HF_CLI="$(command -v "$REPO/.venv/bin/hf" || command -v hf)"
. "$REPO/cluster/stage_models.sh"
nvidia-smi -L
stage_models "$BASE_MODEL" "jinaai/jina-code-embeddings-0.5b"

cleanup() {
  cp -rf "$WORK/out/ce_universal" "$OUT_DIR/" 2>/dev/null || true
  cp -f "$WORK/out/summary.json" "$OUT_DIR/" 2>/dev/null || true
  cp -f "$WORK/out/eval/"*.json "$OUT_DIR/" 2>/dev/null || true
  rm -rf "$WORK" "${HF_HOME:-}"
}
trap cleanup EXIT

cd "$REPO"
TIER1_ARG=()
[ -f "$REPO/results/ce_train_ltr_negatives.jsonl" ] && TIER1_ARG=(--tier1-data "$REPO/results/ce_train_ltr_negatives.jsonl")

"$REPO/.venv/bin/python" scripts/pace_train_universal_ce.py \
  --out "$WORK/out" \
  --work-dir "$WORK" \
  --base "$BASE_MODEL" \
  --per-repo "${PER_REPO:-25}" \
  --epochs "${EPOCHS:-2}" \
  "${TIER1_ARG[@]}"
