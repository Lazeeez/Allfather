#!/bin/bash
# One L40S; pinned public download goes only to compute-node /tmp.
set -euo pipefail
cd "${SLURM_SUBMIT_DIR:?submit from the extracted diagnostic package}"
PYTHON="${ALLFATHER_PYTHON:-$HOME/scratch/Odin/.venv/bin/python}"
export PYTHONUTF8=1 PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
export OMP_NUM_THREADS="${SLURM_CPUS_PER_TASK:-4}"
export HF_HUB_DISABLE_TELEMETRY=1 HF_HUB_DISABLE_IMPLICIT_TOKEN=1
export TEACHER_OUT="$PWD/runs/teacher-${SLURM_JOB_ID:?}"
mkdir "$TEACHER_OUT"
MODEL_TMP=$(mktemp -d "/tmp/allfather-diagnostic-${SLURM_JOB_ID}.XXXXXX")
trap 'rm -rf -- "$MODEL_TMP"' EXIT
trap 'exit 143' TERM
trap 'exit 130' INT
export HF_HOME="$MODEL_TMP/huggingface"
export HF_HUB_CACHE="$HF_HOME/hub" HUGGINGFACE_HUB_CACHE="$HF_HOME/hub"
export HF_XET_CACHE="$HF_HOME/xet" HF_ASSETS_CACHE="$HF_HOME/assets"
export XDG_CACHE_HOME="$MODEL_TMP/cache" TORCH_HOME="$MODEL_TMP/torch"
export CUDA_CACHE_PATH="$MODEL_TMP/cuda" TRITON_CACHE_DIR="$MODEL_TMP/triton"
export TRANSFORMERS_CACHE="$HF_HUB_CACHE"
export TMPDIR="$MODEL_TMP/tmp" TMP="$MODEL_TMP/tmp" TEMP="$MODEL_TMP/tmp"
mkdir -p "$TMPDIR"
export HF_HUB_OFFLINE=0 TRANSFORMERS_OFFLINE=0
echo "Staging Qwen2.5-Coder-7B-Instruct on compute-node temporary storage"
"$PYTHON" scripts/diagnostic_stage_teacher.py \
  --model-dir "$MODEL_TMP/model" --report "$TEACHER_OUT/download.json"
export HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1
"$PYTHON" scripts/diagnostic_teacher.py \
  --tasks inputs/teacher-tasks.jsonl \
  --model-dir "$MODEL_TMP/model" \
  --model-name Qwen/Qwen2.5-Coder-7B-Instruct \
  --out "$TEACHER_OUT"
"$PYTHON" scripts/diagnostic_proposals.py ingest \
  --tasks inputs/teacher-tasks.jsonl --responses "$TEACHER_OUT/responses.jsonl" \
  --out "$TEACHER_OUT/proposals.jsonl"
