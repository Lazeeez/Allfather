#!/bin/bash
# All active work and large data live in compute-node /tmp, never shared scratch.
#SBATCH --signal=B:TERM@120
set -euo pipefail
PACKAGE_DIR="${SLURM_SUBMIT_DIR:?submit from the extracted diagnostic package}"
PYTHON="${ALLFATHER_PYTHON:-$HOME/scratch/Odin/.venv/bin/python}"
RESULTS_DIR="${ALLFATHER_RESULTS_DIR:-$HOME/diagnostic-results}"
export PYTHONUTF8=1 PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
# exec delivers Slurm early TERM for partial-result export.
exec "$PYTHON" "$PACKAGE_DIR/scripts/diagnostic_pace_job.py" --package "$PACKAGE_DIR" --results "$RESULTS_DIR"
