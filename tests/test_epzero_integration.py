from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import pytest

from allfather import cli
from allfather.local import LocalEngine
from allfather.search.epzero_index import EpzeroMultiVectorIndex, EpzeroVectorIndex

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "web" / "src" / "assets"


def test_batched_maxsim_snapshot_survives_updates() -> None:
    rng = np.random.default_rng(71)
    docs = rng.normal(size=(270, 2, 384)).astype(np.float32)
    queries = rng.normal(size=(2, 384)).astype(np.float32)
    index = EpzeroMultiVectorIndex.build(list(docs))
    snapshot = index.snapshot_views(list(range(len(docs))))
    index.add(10, np.zeros_like(docs[10]))
    expected = np.stack([(doc @ queries.T).max(axis=0) for doc in docs])
    actual = index.score_view_pairs(snapshot, queries)
    np.testing.assert_allclose(actual, expected, atol=3e-5)
    np.testing.assert_array_equal(actual.argmax(axis=0), expected.argmax(axis=0))


def test_native_epzero_round_trip_and_updates(tmp_path: Path) -> None:
    pytest.importorskip("epzero")
    vectors = np.eye(32, dtype=np.float32)
    idx = EpzeroVectorIndex.build(vectors[:-1])
    assert idx is not None
    path = tmp_path / "test.epz"
    assert idx.save(path)
    assert EpzeroVectorIndex.load(path, size=31, dim=16) is None
    restored = EpzeroVectorIndex.load(path, size=31, dim=32)
    assert restored is not None
    assert restored.add(vectors[-1:], np.array([31]))
    assert restored.delete([0, 1])
    assert restored.maintain(dry_run=True)["actions"] == []
    restored.maintain()
    labels, _ = restored.search(vectors[31], k=32, vectors=vectors)
    assert labels[0] == 31
    assert set(labels) == set(range(2, 32))


def test_native_multivector_matches_dot_products() -> None:
    pytest.importorskip("epzero")
    rng = np.random.default_rng(10)
    docs = [rng.normal(size=(3, 16)).astype(np.float32) for _ in range(4)]
    q = rng.normal(size=16).astype(np.float32)
    index = EpzeroMultiVectorIndex.build(docs)
    assert index._native is not None
    assert index.is_native is True
    np.testing.assert_allclose(index.maxsim_scores(q), [(d @ q).max() for d in docs], atol=1e-5)

    inc = EpzeroMultiVectorIndex.create(16, metric="ip")
    assert inc.is_native is True
    assert inc.add(10, docs[0])
    assert inc.add(42, docs[2])
    assert inc.has_doc(10) and inc.has_doc(42) and not inc.has_doc(7)
    np.testing.assert_allclose(
        inc.score_docs([10, 42], q),
        [(docs[0] @ q).max(), (docs[2] @ q).max()],
        atol=1e-5,
    )


def _make_long_function_repo(repo: Path) -> Path:
    (repo / "src").mkdir(parents=True, exist_ok=True)
    padding = "\n".join(f"    total += step_{i}" for i in range(18))
    (repo / "src" / "auth.py").write_text(
        "def strip_authorization_on_cross_host_redirect(headers, old_host, new_host):\n"
        '    """Remove sensitive Authorization credentials when redirecting across hosts."""\n'
        "    total = 0\n" + padding + "\n    if old_host != new_host:\n"
        '        if "Authorization" in headers:\n'
        '            raise ValueError("cross-host redirect leaked Authorization header")\n'
        "    return headers\n\n"
        "def normalize_request_headers(raw_headers):\n"
        "    total = 0\n"
        + padding
        + "\n    return {k.lower(): v for k, v in raw_headers.items()}\n",
        encoding="utf-8",
    )
    (repo / "src" / "cache.py").write_text(
        "def evict_stale_cache_entries(entries, deadline):\n"
        '    """Purge expired entries from the in-memory LRU cache."""\n'
        "    total = 0\n" + padding + "\n    if deadline < 0:\n"
        '        raise RuntimeError("cache eviction deadline must be non-negative")\n'
        "    return [e for e in entries if e >= deadline]\n",
        encoding="utf-8",
    )
    return repo


def test_local_engine_uses_native_epzero_multivector_with_numpy_parity(tmp_path: Path) -> None:
    pytest.importorskip("epzero")
    repo = _make_long_function_repo(tmp_path / "repo")
    query = "cross-host redirect leaked Authorization header in strip_authorization_on_cross_host_redirect"

    with (
        LocalEngine(repo, assets_dir=ASSETS, persist_cache=False, ann="auto") as eng_native,
        LocalEngine(repo, assets_dir=ASSETS, persist_cache=False, ann="exact") as eng_exact,
    ):
        res_native = eng_native.locate(query, top_k_results=5)
        res_exact = eng_exact.locate(query, top_k_results=5)

        assert eng_native._view is not None
        mv_idx = eng_native._view.multi_vector_index
        assert mv_idx is not None
        assert mv_idx.is_native is True
        assert len(mv_idx) >= 1
        assert eng_native.status()["multi_view_backend"] == "epzero"

        assert eng_exact._view is not None
        assert eng_exact._view.multi_vector_index is None
        assert eng_exact.status()["multi_view_backend"] == "numpy"

        assert [h.id for h in res_native.hits] == [h.id for h in res_exact.hits]
        assert res_native.hits[0].qualname == "strip_authorization_on_cross_host_redirect"
        np.testing.assert_allclose(
            [h.score for h in res_native.hits],
            [h.score for h in res_exact.hits],
            atol=1e-4,
        )
        np.testing.assert_allclose(
            [h.semantic for h in res_native.hits if h.semantic is not None],
            [h.semantic for h in res_exact.hits if h.semantic is not None],
            atol=1e-5,
        )

        # Thread-safe concurrent queries reusing the same native EpzeroMultiVectorIndex
        queries = [
            query,
            "cache eviction deadline must be non-negative in evict_stale_cache_entries",
            "normalize_request_headers lowercase header mapping",
        ]
        with ThreadPoolExecutor(max_workers=3) as pool:
            futs = [pool.submit(eng_native.locate, q, top_k_results=3) for q in queries * 2]
            results = [f.result() for f in futs]
        assert results[0].hits[0].qualname == "strip_authorization_on_cross_host_redirect"
        assert results[1].hits[0].qualname == "evict_stale_cache_entries"


def test_local_engine_multivector_falls_back_when_epzero_absent(
    tmp_path: Path, monkeypatch
) -> None:
    repo = _make_long_function_repo(tmp_path / "repo")
    monkeypatch.setattr("allfather.local.epzero_available", lambda: False)
    with LocalEngine(repo, assets_dir=ASSETS, persist_cache=False, ann="auto") as eng:
        res = eng.locate("cache eviction deadline must be non-negative")
        assert eng._view is not None
        assert eng._view.multi_vector_index is None
        assert eng.status()["multi_view_backend"] == "numpy"
        assert res.hits[0].qualname == "evict_stale_cache_entries"


@pytest.mark.parametrize("flags", [["--ann", "exact"], ["--boost-history"], ["--cluster"]])
def test_locate_keeps_cli_overrides_local(tmp_path, monkeypatch, flags):
    def unexpected_remote(*args, **kwargs):
        pytest.fail("daemon cannot honor these options")

    monkeypatch.setattr("allfather.daemon.try_daemon_call", unexpected_remote)
    monkeypatch.setenv("ALLFATHER_LOCAL_CACHE_DIR", str(tmp_path / "cache"))
    (tmp_path / "sample.py").write_text("def example(): return 1\n", encoding="utf-8")
    cli.main(["locate", "example", "--path", str(tmp_path), "--json", *flags])
