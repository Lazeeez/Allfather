#!/bin/bash
# CPU-only smoke check. Submit with the account/CPU partition permitted by your PACE allocation.
set -euo pipefail
cd "${SLURM_SUBMIT_DIR:?submit from the Allfather repository}"
PYTHON="${ALLFATHER_PYTHON:-$PWD/.venv/bin/python}"
export PYTHONUTF8=1 PYTHONUNBUFFERED=1
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1
"$PYTHON" scripts/diagnostic_pilot.py \
  --out "${PILOT_OUT:-runs/diagnostic-smoke-${SLURM_JOB_ID:?run through sbatch}}"
