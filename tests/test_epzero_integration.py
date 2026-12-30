from pathlib import Path

import numpy as np
import pytest

from allfather import cli
from allfather.search.epzero_index import EpzeroMultiVectorIndex, EpzeroVectorIndex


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
    np.testing.assert_allclose(index.maxsim_scores(q), [(d @ q).max() for d in docs], atol=1e-5)


@pytest.mark.parametrize("flags", [["--ann", "exact"], ["--boost-history"], ["--cluster"]])
def test_locate_keeps_cli_overrides_local(tmp_path, monkeypatch, flags):
    def unexpected_remote(*args, **kwargs):
        pytest.fail("daemon cannot honor these options")

    monkeypatch.setattr("allfather.daemon.try_daemon_call", unexpected_remote)
    monkeypatch.setenv("ALLFATHER_LOCAL_CACHE_DIR", str(tmp_path / "cache"))
    (tmp_path / "sample.py").write_text("def example(): return 1\n", encoding="utf-8")
    cli.main(["locate", "example", "--path", str(tmp_path), "--json", *flags])
