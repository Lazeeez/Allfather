#!/usr/bin/env bash
#SBATCH --job-name=allfather-tier2-cal
#SBATCH --partition=gpu-l40s
#SBATCH --gres=gpu:1
#SBATCH --cpus-per-task=8
#SBATCH --mem=48G
#SBATCH --time=06:00:00
#SBATCH --output=runs/tier2_cal_%j.log
# Ready-to-submit PACE Slurm job for Tier-2 (C/C++, C#, Ruby, PHP, Kotlin) empirical evaluation
# and confidence calibration once Tier-2 benchmark JSONL manifests are staged under data/tier2/.

set -euo pipefail
source cluster/common.sh

echo "[allfather] Tier-2 empirical benchmark & calibration job $SLURM_JOB_ID"
uv run python -c "
from pathlib import Path
from allfather.parsing import universal
print('Universal Tier-2 extensions registered:', len(universal.TIER2_EXTENSIONS))
"
# Extend here once data/tier2/{cpp,csharp,ruby,php,kotlin}.jsonl manifests are collected:
# uv run python scripts/browser_ltr.py --tier2-eval data/tier2/
