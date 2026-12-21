#!/usr/bin/env bash
# Launch all parallel PACE research jobs simultaneously with site.env settings.
# Usage:
#   bash cluster/research/submit_all.sh --dry-run
#   bash cluster/research/submit_all.sh
#   bash cluster/research/submit_all.sh --gpu-only
#   bash cluster/research/submit_all.sh --with-ce4b
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
[ -f "$REPO/cluster/site.env" ] && set -a && . "$REPO/cluster/site.env" && set +a

DRY=0
WITH_CE4B=0
GPU_ONLY=0
for arg in "$@"; do
  case "$arg" in
    --dry-run) DRY=1 ;;
    --with-ce4b) WITH_CE4B=1 ;;
    --gpu-only) GPU_ONLY=1 ;;
    *) echo "Unknown flag: $arg" >&2; exit 2 ;;
  esac
done

mkdir -p "$REPO/runs" "$HOME/pace-results"
COMMON_ARGS=()
[ -n "${SLURM_ACCOUNT:-}" ] && COMMON_ARGS+=(--account="$SLURM_ACCOUNT")
[ -n "${SLURM_QOS:-}" ] && COMMON_ARGS+=(--qos="$SLURM_QOS")
GPU_PART="${SLURM_PARTITION:-ice-gpu}"
CPU_PART="${CPU_PARTITION:-ice-cpu}"
GPU_GRES="gpu:${GPU_TYPE:-h100}:1"

submit() {
  local label="$1"; shift
  if [ "$DRY" = 1 ]; then
    echo "[dry-run] $label: sbatch ${COMMON_ARGS[*]} $*"
  else
    local jid
    jid=$(sbatch --parsable "${COMMON_ARGS[@]}" "$@")
    echo "[submitted] $label -> Slurm job $jid"
  fi
}

cd "$REPO"
# 1. Stage-4 Listwise Call-Graph Cluster Reranker on vLLM
submit "listwise-vllm" --partition="$GPU_PART" --gres="$GPU_GRES" --export="ALL,REPO=$REPO" cluster/research/listwise_vllm.sbatch

# 2. ADR 0038 Track A: Calibrated Localizer-as-Agent-Tool & Anchoring Study
submit "anchoring-agent" --partition="$GPU_PART" --gres="$GPU_GRES" --export="ALL,REPO=$REPO" cluster/research/anchoring_agent.sbatch

# 3. Tier-2 Universal Language Benchmark & Platt Confidence Calibration (CPU node)
if [ "$GPU_ONLY" = 0 ]; then
  submit "tier2-calibration" --partition="$CPU_PART" --export="ALL,REPO=$REPO" cluster/research/tier2_calibration.sbatch
fi

# 4. Optional: Candidate C (Qwen3-Reranker-4B) 5-fold multilingual reranker
if [ "$WITH_CE4B" = 1 ]; then
  submit "ce-multilang-4b" --partition="$GPU_PART" --array=0-4 --gres="$GPU_GRES" --time=16:00:00 --export="ALL,CANDIDATE=C" cluster/ce_multilang/fold.sbatch
fi

echo ""
echo "Monitor all jobs: squeue -u $USER"
echo "Bounded results land in: \$HOME/pace-results/"
