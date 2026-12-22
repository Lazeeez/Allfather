"""Benchmark exact NumPy BLAS dot-product vs Epzero C++20 HNSW at monorepo scale.

Usage:
    python benchmarks/bench_epzero_scale.py --sizes 10000 50000 100000 --dim 256 --queries 100
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from allfather.search.epzero_index import EpzeroVectorIndex, epzero_available  # noqa: E402


def bench_size(n: int, dim: int, n_queries: int, k: int, recall: float) -> dict:
    rng = np.random.default_rng(42)
    vecs = rng.standard_normal((n, dim)).astype(np.float32)
    vecs /= np.linalg.norm(vecs, axis=1, keepdims=True) + 1e-12
    queries = rng.standard_normal((n_queries, dim)).astype(np.float32)
    queries /= np.linalg.norm(queries, axis=1, keepdims=True) + 1e-12

    # Exact BLAS baseline
    exact_times: list[float] = []
    exact_top: list[set[int]] = []
    for q in queries:
        t0 = time.perf_counter()
        sims = vecs @ q
        top = np.argpartition(-sims, k - 1)[:k]
        top = top[np.argsort(-sims[top])]
        exact_times.append((time.perf_counter() - t0) * 1000.0)
        exact_top.append(set(int(i) for i in top))

    row = {
        "n_units": n,
        "dim": dim,
        "exact_p50_ms": round(float(np.median(exact_times)), 3),
        "exact_p95_ms": round(float(np.percentile(exact_times, 95)), 3),
    }

    if not epzero_available():
        row["epzero"] = "not installed (pip install 'allfather[epzero]')"
        return row

    t_build = time.perf_counter()
    idx = EpzeroVectorIndex.build(vecs, metric="cosine", recall=recall)
    build_ms = (time.perf_counter() - t_build) * 1000.0
    assert idx is not None

    ann_times: list[float] = []
    recalls: list[float] = []
    for q, gold in zip(queries, exact_top, strict=True):
        t0 = time.perf_counter()
        cand, _ = idx.search(q, k=max(k, 200), vectors=vecs)
        ann_times.append((time.perf_counter() - t0) * 1000.0)
        got = set(int(i) for i in cand[:k])
        recalls.append(len(got & gold) / k)

    p50_ann = float(np.median(ann_times))
    row.update(
        {
            "epzero_build_ms": round(build_ms, 1),
            "epzero_p50_ms": round(p50_ann, 3),
            "epzero_p95_ms": round(float(np.percentile(ann_times, 95)), 3),
            "speedup_p50": round(row["exact_p50_ms"] / max(p50_ann, 1e-4), 2),
            f"recall@{k}": round(float(np.mean(recalls)), 4),
        }
    )
    return row


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--sizes", type=int, nargs="+", default=[10000, 50000, 100000])
    ap.add_argument("--dim", type=int, default=256)
    ap.add_argument("--queries", type=int, default=100)
    ap.add_argument("-k", type=int, default=10)
    ap.add_argument("--recall", type=float, default=0.98)
    args = ap.parse_args()
    rows = [bench_size(n, args.dim, args.queries, args.k, args.recall) for n in args.sizes]
    print(json.dumps(rows, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
