"""Optional Epzero (https://epzero.dev) C++20 HNSW vector index backend for Allfather.

Accelerates dense semantic candidate generation on large monorepos (5k–500k+ functions)
and multi-repo workspaces with recall-targeted HNSW (`recall=0.98`), disk persistence
(`.epz`), and incremental `add`/`delete`/`maintain` updates.

Small repositories (< `DEFAULT_EPZERO_THRESHOLD` units) stay on exact NumPy BLAS dot
products where brute-force is < 1 ms with 100% recall and zero graph-build overhead.
"""

from __future__ import annotations

import contextlib
import importlib
import importlib.util
import os
import threading
from pathlib import Path
from typing import Any

import numpy as np

DEFAULT_EPZERO_THRESHOLD = 4096


def epzero_available() -> bool:
    """Return True if the `epzero` C++20 package is installed."""
    return importlib.util.find_spec("epzero") is not None


def default_ann_mode() -> str:
    mode = os.environ.get("ALLFATHER_ANN", "auto").strip().lower()
    return mode if mode in ("auto", "exact", "epzero") else "auto"


def default_ann_threshold() -> int:
    raw = os.environ.get("ALLFATHER_EPZERO_THRESHOLD", "").strip()
    if raw.isdigit():
        return max(1, int(raw))
    return DEFAULT_EPZERO_THRESHOLD


def _load_backend(backend: Any | None = None) -> Any | None:
    if backend is not None:
        return backend
    if not epzero_available():
        return None
    try:
        return importlib.import_module("epzero")
    except Exception:
        return None


class EpzeroVectorIndex:
    """Recall-targeted C++20 HNSW index backed by `epzero` with exact cosine rescoring."""

    def __init__(
        self,
        index: Any,
        *,
        size: int,
        dim: int,
        metric: str = "cosine",
        recall: float = 0.98,
        backend: Any | None = None,
    ) -> None:
        self._index = index
        self._backend = backend
        self.size = size
        self.dim = dim
        self.metric = metric
        self.recall = recall

    @classmethod
    def build(
        cls,
        vectors: np.ndarray,
        *,
        metric: str = "cosine",
        recall: float = 0.98,
        backend: Any | None = None,
    ) -> EpzeroVectorIndex | None:
        mod = _load_backend(backend)
        if mod is None or vectors.ndim != 2 or vectors.shape[0] == 0:
            return None
        arr = np.ascontiguousarray(vectors, dtype=np.float32)
        idx = mod.build(arr, metric=metric, recall=float(recall))
        return cls(idx, size=len(arr), dim=arr.shape[1], metric=metric, recall=recall, backend=mod)

    @classmethod
    def load(
        cls,
        path: Path,
        *,
        size: int,
        dim: int,
        metric: str = "cosine",
        recall: float = 0.98,
        backend: Any | None = None,
    ) -> EpzeroVectorIndex | None:
        mod = _load_backend(backend)
        if mod is None or not path.is_file():
            return None
        try:
            idx = mod.Index.load(str(path))
            if idx.dim != dim or idx.params["metric"] != metric or len(idx) != size:
                return None
        except Exception:
            return None
        return cls(idx, size=size, dim=dim, metric=metric, recall=recall, backend=mod)

    def save(self, path: Path) -> bool:
        tmp: Path | None = None
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
            self._index.save(str(tmp))
            os.replace(tmp, path)
            return True
        except Exception:
            if tmp is not None:
                with contextlib.suppress(OSError):
                    tmp.unlink()
            return False

    def search(
        self,
        query: np.ndarray,
        k: int = 200,
        *,
        vectors: np.ndarray | None = None,
    ) -> tuple[np.ndarray, np.ndarray]:
        """Return `(indices, cosine_similarities)` for a single 1D unit-normalized query vector.

        When `vectors` is supplied, exact inner products are computed on the ANN candidate set
        so downstream LambdaMART features and confidence calibration stay bit-consistent.
        """
        if self.size <= 0:
            return np.empty(0, dtype=np.int64), np.empty(0, dtype=np.float32)
        k_eff = max(1, min(int(k), self.size))
        q = np.ascontiguousarray(np.asarray(query, dtype=np.float32).reshape(1, -1))
        labels, dists = self._index.search(q, k=k_eff)
        idx = np.asarray(labels[0], dtype=np.int64)
        valid = (idx >= 0) & (idx < self.size)
        idx = idx[valid]
        if not len(idx):
            return idx, np.empty(0, dtype=np.float32)
        if vectors is not None:
            sims = (vectors[idx] @ q[0]).astype(np.float32)
            order = np.argsort(-sims, kind="stable")
            return idx[order], sims[order]
        raw_d = np.asarray(dists[0], dtype=np.float32)[valid]
        sims = (1.0 - raw_d) if self.metric == "cosine" else -raw_d
        return idx, sims.astype(np.float32)

    def add(self, vectors: np.ndarray, ids: np.ndarray) -> bool:
        if not hasattr(self._index, "add"):
            return False
        arr = np.ascontiguousarray(vectors, dtype=np.float32)
        labels = np.asarray(ids, dtype=np.int64)
        if labels.ndim != 1 or np.any(labels < 0):
            raise ValueError("labels must be non-negative row indices")
        self._index.add(arr, labels=labels)
        if labels.size:
            self.size = max(self.size, int(labels.max()) + 1)
        return True

    def delete(self, ids: np.ndarray | list[int]) -> bool:
        if not hasattr(self._index, "remove"):
            return False
        removed = False
        for label in ids:
            removed = self._index.remove(int(label)) or removed
        return removed

    def maintain(self, *, dry_run: bool = False) -> Any:
        if not hasattr(self._backend, "auto_maintain"):
            return None
        report = self._backend.auto_maintain(self._index, dry_run=dry_run)
        if not dry_run and report.get("index") is not None:
            self._index = report["index"]
        return report


class EpzeroMultiVectorIndex:
    """Late-interaction multi-view index backed by `epzero.MultiVectorIndex` (or NumPy MaxSim fallback).

    Stores multiple semantic views per function (e.g. signature+path, docstring/error strings,
    and full body) and scores queries with ColBERT-style MaxSim so long functions never dilute
    their signature or error-message signal.
    """

    def __init__(
        self,
        native: Any | None,
        views: list[np.ndarray] | None = None,
        *,
        dim: int = 0,
        views_by_id: dict[int, np.ndarray] | None = None,
    ) -> None:
        self._native = native
        self._views: list[np.ndarray] = list(views) if views is not None else []
        self._views_by_id: dict[int, np.ndarray] = (
            dict(views_by_id)
            if views_by_id is not None
            else {i: v for i, v in enumerate(self._views)}
        )
        self.dim = dim or next(
            (int(m.shape[1]) for m in self._views_by_id.values() if m.ndim == 2 and m.shape[0]),
            0,
        )

    @property
    def is_native(self) -> bool:
        """Return True when backed by the native C++20 SIMD `epzero.MultiVectorIndex`."""
        return self._native is not None

    def __len__(self) -> int:
        return len(self._views_by_id)

    def has_doc(self, doc_id: int) -> bool:
        return int(doc_id) in self._views_by_id

    @classmethod
    def create(
        cls,
        dim: int,
        *,
        metric: str = "ip",
        backend: Any | None = None,
    ) -> EpzeroMultiVectorIndex:
        """Create an empty incremental multi-vector index keyed by integer document IDs."""
        mod = _load_backend(backend)
        native = None
        if mod is not None and dim > 0 and hasattr(mod, "MultiVectorIndex"):
            try:
                mv = mod.MultiVectorIndex(int(dim), metric=metric)
                if hasattr(mv, "add") and hasattr(mv, "score"):
                    native = mv
            except Exception:
                native = None
        return cls(native, [], dim=int(dim), views_by_id={})

    @classmethod
    def build(
        cls,
        views_per_doc: list[np.ndarray],
        *,
        backend: Any | None = None,
    ) -> EpzeroMultiVectorIndex:
        dim = next((int(m.shape[1]) for m in views_per_doc if m.ndim == 2 and m.shape[0]), 0)
        idx = cls.create(dim, metric="ip", backend=backend)
        idx._views = [np.ascontiguousarray(v, dtype=np.float32) for v in views_per_doc]
        for doc_id, arr in enumerate(idx._views):
            if arr.ndim == 2 and arr.shape[0] > 0:
                idx.add(doc_id, arr)
        return idx

    def add(self, doc_id: int, views: np.ndarray) -> bool:
        """Insert or update multi-view token embeddings `(n_views, dim)` for `doc_id`."""
        arr = np.ascontiguousarray(views, dtype=np.float32)
        if arr.ndim != 2 or arr.shape[0] == 0:
            return False
        if self.dim == 0:
            self.dim = int(arr.shape[1])
        elif arr.shape[1] != self.dim:
            return False
        did = int(doc_id)
        if self._native is not None:
            try:
                if did in self._views_by_id and hasattr(self._native, "remove"):
                    self._native.remove(did)
                self._native.add(did, arr)
            except Exception:
                self._native = None
        self._views_by_id[did] = arr
        return True

    def snapshot_views(self, doc_ids: list[int]) -> tuple[np.ndarray, ...]:
        """Pin the current arrays under the caller's lock. Updates replace whole arrays."""
        return tuple(self._views_by_id[int(i)] for i in doc_ids)

    @staticmethod
    def score_view_pairs(views: tuple[np.ndarray, ...], queries: np.ndarray) -> np.ndarray:
        """Batch body/signature inner products for both query variants outside the state lock."""
        rows = np.stack(views)
        return np.einsum("nvd,qd->nvq", rows, queries, optimize=False).max(axis=1)

    def score_docs(self, doc_ids: list[int] | np.ndarray, query_vec: np.ndarray) -> np.ndarray:
        """Compute per-document MaxSim score for the specified integer `doc_ids`."""
        q = np.ascontiguousarray(np.asarray(query_vec, dtype=np.float32).reshape(-1))
        q2d = q.reshape(1, -1)
        ids = [int(d) for d in doc_ids]
        out = np.full(len(ids), -1.0, dtype=np.float32)
        for pos, did in enumerate(ids):
            mat = self._views_by_id.get(did)
            if mat is None or mat.ndim != 2 or mat.shape[0] == 0 or mat.shape[1] != q.shape[0]:
                continue
            if self._native is not None:
                out[pos] = np.float32(self._native.score(did, q2d))
            else:
                out[pos] = np.float32((mat @ q).max())
        return out

    def maxsim_scores(self, query_vec: np.ndarray) -> np.ndarray:
        """Compute per-document MaxSim cosine score `max_v (doc_view_v @ query_vec)`."""
        n = len(self._views)
        if n == 0 and self._views_by_id:
            n = max(self._views_by_id) + 1
        return self.score_docs(list(range(n)), query_vec)
