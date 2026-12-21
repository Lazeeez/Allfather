#!/bin/bash
# Submit with an approved account/partition and one GPU large enough for the chosen model.
# This script consumes already staged model files and never downloads them.
set -euo pipefail
cd "${SLURM_SUBMIT_DIR:?submit from the repository checkout}"
PYTHON="${ALLFATHER_PYTHON:-$PWD/.venv/bin/python}"
export PYTHONUTF8=1 PYTHONUNBUFFERED=1
export HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 HF_HUB_DISABLE_TELEMETRY=1
"$PYTHON" scripts/diagnostic_teacher.py \
  --tasks "${TEACHER_TASKS:?path to public teacher-tasks.jsonl}" \
  --model-dir "${TEACHER_MODEL_DIR:?path to a local safetensors chat model}" \
  --model-name "${TEACHER_MODEL_NAME:?model identifier for provenance}" \
  --out "${TEACHER_OUT:-runs/diagnostic-teacher-${SLURM_JOB_ID:?}}"
