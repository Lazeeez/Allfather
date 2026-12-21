#!/usr/bin/env bash
#SBATCH --job-name=allfather-tier2-cal
#SBATCH --cpus-per-task=8
#SBATCH --mem=32G
#SBATCH --time=04:00:00
#SBATCH --output=runs/tier2_cal_%j.log
# PACE Tier-2 Universal Language Benchmark & Confidence Calibration (C++, C#, Ruby, PHP, Kotlin).
# Uses compute-node local $TMPDIR for all git clones; copies only bounded JSON summaries to $OUT_DIR.
set -euo pipefail

REPO="${REPO:-${SLURM_SUBMIT_DIR:-$(pwd)}}"
[ -f "$REPO/cluster/site.env" ] && set -a && . "$REPO/cluster/site.env" && set +a
export PYTHONUTF8=1
OUT_DIR="${OUT_DIR:-$HOME/pace-results/tier2-${SLURM_JOB_ID:-local}}"
WORK="${TMPDIR:-/tmp}/allfather-tier2-${SLURM_JOB_ID:-$$}"
mkdir -p "$OUT_DIR" "$WORK/out"

cleanup() {
  cp -f "$WORK/out/"*.json "$WORK/out/"*.jsonl "$OUT_DIR/" 2>/dev/null || true
  rm -rf "$WORK"
}
trap cleanup EXIT

cd "$REPO"
"$REPO/.venv/bin/python" scripts/tier2_benchmark.py \
  --out "$WORK/out" \
  --work-dir "$WORK" \
  --per-repo "${PER_REPO:-12}"
