#!/bin/bash
# Source this in a GPU job. Everything the job writes stays in the node's /tmp; OUT_DIR only gets copies of the small
# result files, every two minutes and at the end. A full home directory therefore cannot stop a run.

node_local_start() {   # node_local_start NAME: sets WORK and LOCAL_OUT, and moves the caches
  WORK="${TMPDIR:-/tmp}/allfather-$1-${SLURM_JOB_ID:-$$}"
  LOCAL_OUT="$WORK/out"
  mkdir -p "$LOCAL_OUT" "$WORK/cache"
  export XDG_CACHE_HOME="$WORK/cache" VLLM_CACHE_ROOT="$WORK/cache/vllm" TORCH_HOME="$WORK/cache/torch"
  export TRITON_CACHE_DIR="$WORK/cache/triton" CUDA_CACHE_PATH="$WORK/cache/nv" VLLM_NO_USAGE_STATS=1
  if ! { mkdir -p "$OUT_DIR" && echo ok > "$OUT_DIR/.probe"; } 2>/dev/null; then
    OUT_DIR="$HOME/scratch/pace-results/$(basename "$OUT_DIR")"
    echo "the results directory is not writable, using $OUT_DIR"
    mkdir -p "$OUT_DIR"; echo ok > "$OUT_DIR/.probe"
  fi
  rm -f "$OUT_DIR/.probe"
  cp "$OUT_DIR"/*.json* "$LOCAL_OUT/" 2>/dev/null || true   # continue an earlier run
  ( while sleep 120; do node_local_save; done ) &
  NODE_LOCAL_SYNC=$!
}

node_local_save() {
  local f
  for f in "$LOCAL_OUT"/*.json*; do
    [ -f "$f" ] || continue
    # Copy under another name first, so that a failed copy never damages the last good one.
    cp "$f" "$OUT_DIR/.$(basename "$f").part" && mv "$OUT_DIR/.$(basename "$f").part" "$OUT_DIR/$(basename "$f")" || true
  done
  [ ! -f "$WORK/vllm.log" ] || tail -n 300 "$WORK/vllm.log" > "$OUT_DIR/vllm_tail.log" || true
}

node_local_stop() {
  kill "${NODE_LOCAL_SYNC:-}" 2>/dev/null || true
  node_local_save
  rm -rf "$WORK"
}

gpu_check() {   # a GPU with memory errors otherwise fails only after the model has been downloaded
  "$VLLM_ENV/bin/python" - <<'PY' || { echo "BAD GPU on $(hostname): resubmit with --exclude=$(hostname -s)" >&2; return 1; }
import torch
for i in range(torch.cuda.device_count()):
    x = torch.ones(4096, 4096, device=f"cuda:{i}")
    assert float((x @ x)[0, 0]) == 4096.0
    print(f"GPU {i} ok: {torch.cuda.get_device_name(i)}")
assert torch.cuda.device_count() > 0, "no GPU visible"
PY
}
