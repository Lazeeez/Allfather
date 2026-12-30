"""Regression tests for P0/P1/P2 security, concurrency, cache, CLI, MCP, and Action fixes."""

from __future__ import annotations

import io
import json
import subprocess
import sys
import threading
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import pytest

from allfather.cli import _print_locate_text
from allfather.cli import main as cli_main
from allfather.daemon import WorkspaceHub, make_http_server
from allfather.git_intel import LocalGitIntel
from allfather.local import LocalEngine, _default_local_cache_path, _LocalDiskCache
from allfather.mcp import SERVER_INFO, TOOL_SCHEMAS, MCPServer, serve_stdio
from allfather.parsing import universal
from allfather.rank.listwise import ListwiseConfig, _extract_json_object, rerank_listwise

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "web" / "src" / "assets"


def _init_git_repo(repo: Path) -> None:
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.email", "test@allfather.dev"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "Allfather Test"], cwd=repo, check=True)


def test_cli_locate_default_text_handles_why_pairs_and_federated(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "sessions.py").write_text(
        "def rebuild_auth(headers, url):\n"
        "    if url.startswith('https://'):\n"
        "        headers.pop('Authorization', None)\n"
        "    return headers\n",
        encoding="utf-8",
    )
    cli_main(
        [
            "locate",
            "rebuild_auth drops Authorization header on redirect",
            "--path",
            str(tmp_path),
            "--assets",
            str(ASSETS),
            "--no-semantic",
            "--no-daemon",
        ]
    )
    out = capsys.readouterr().out
    assert "rebuild_auth" in out
    assert "confidence:" in out

    # Federated payload (without top-level diagnostics) must also render cleanly.
    _print_locate_text(
        {
            "federated": True,
            "repos": ["api", "web"],
            "hits": [
                {
                    "repo": "api",
                    "path": "src/sessions.py",
                    "start_line": 1,
                    "end_line": 4,
                    "qualname": "rebuild_auth",
                    "why": [["Named in the issue", 0.91], {"label": "Shape", "contribution": 0.1}],
                    "reasons": ["named in issue"],
                }
            ],
        }
    )
    fed_out = capsys.readouterr().out
    assert "Federated locate" in fed_out
    assert "[api] src/sessions.py:1-4" in fed_out
    assert "Named in the issue +0.91" in fed_out


def test_git_intel_working_diff_blocks_option_injection(tmp_path: Path) -> None:
    _init_git_repo(tmp_path)
    src = tmp_path / "app.py"
    src.write_text("def compute(x):\n    return x + 1\n", encoding="utf-8")
    subprocess.run(["git", "add", "app.py"], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-qm", "initial"], cwd=tmp_path, check=True)

    src.write_text("def compute(x):\n    return x + 2\n", encoding="utf-8")
    subprocess.run(["git", "add", "app.py"], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-qm", "fix: bump offset"], cwd=tmp_path, check=True)

    intel = LocalGitIntel(tmp_path)
    pwned = tmp_path / "pwned.txt"
    for bad_ref in (
        f"--output={pwned}",
        "-p",
        "HEAD --output=evil",
        "HEAD\n--stat",
        "HEAD..HEAD..HEAD",
        "nonexistent_ref_xyz",
    ):
        with pytest.raises(ValueError):
            intel.working_diff(ref=bad_ref)
    assert not pwned.exists()

    changed = intel.working_diff(ref="HEAD~1..HEAD")
    assert len(changed) == 1 and changed[0].path == "app.py"


def test_local_disk_cache_multithreaded_and_zero_pickle_snapshot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cache_dir = tmp_path / "cache"
    monkeypatch.setenv("ALLFATHER_LOCAL_CACHE_DIR", str(cache_dir))

    repo = tmp_path / "repo"
    (repo / "src").mkdir(parents=True)
    (repo / "tests").mkdir(parents=True)
    for i in range(36):
        (repo / "src" / f"m_{i:02d}.py").write_text(
            f"def worker_{i}(val):\n    return val + {i}\n", encoding="utf-8"
        )
    (repo / "tests" / "test_worker.py").write_text(
        "def test_worker_0():\n    assert True\n", encoding="utf-8"
    )

    with LocalEngine(repo, assets_dir=ASSETS, use_semantic=False, persist_cache=True) as eng:
        # Multi-threaded locate & search_code must share SQLite cache and locks cleanly.
        def _worker(i: int) -> str:
            res = eng.locate(f"worker_{i:02d} returns wrong value")
            return res.hits[0].qualname

        with ThreadPoolExecutor(max_workers=6) as pool:
            names = list(pool.map(_worker, range(6)))
        assert len(names) == 6

        # Snapshot cache uses safe .snap.npz, never .snap.pkl
        snaps = list(cache_dir.glob("*.snap.npz"))
        assert snaps and not list(cache_dir.glob("*.snap.pkl"))

        # Legacy/corrupt .snap.pkl is ignored safely
        legacy = _default_local_cache_path(repo).with_suffix(".snap.pkl")
        legacy.write_bytes(b"NOT A VALID PICKLE")

        # Separate snapshot for include_tests=True must not clobber include_tests=False
        v_tests, _ = eng.sync(include_tests=True)
        assert any("test_worker.py" in u.path for u in v_tests.units)

    with LocalEngine(repo, assets_dir=ASSETS, use_semantic=False, persist_cache=True) as eng2:
        v2, _ = eng2.sync(include_tests=False)
        assert eng2._last_stats.get("snapshot_cache_hit") == 1
        assert all("test_worker.py" not in u.path for u in v2.units)

    # Direct multi-threaded _LocalDiskCache vector read/write + close
    disk = _LocalDiskCache(tmp_path / "mt.sqlite")
    vec = np.ones(4, dtype=np.float32)

    def _rw(idx: int) -> int:
        k = f"k{idx:04d}".encode()
        disk.put_vectors([(k, vec)])
        got = disk.get_vectors([k], 4)
        return len(got)

    with ThreadPoolExecutor(max_workers=4) as pool:
        assert all(c == 1 for c in pool.map(_rw, range(16)))
    disk.close()


def test_epzero_prunes_stale_siblings_on_save(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cache_dir = tmp_path / "cache"
    monkeypatch.setenv("ALLFATHER_LOCAL_CACHE_DIR", str(cache_dir))

    class _Idx:
        def __init__(self, vecs: np.ndarray) -> None:
            self.vecs = vecs
            self.dim = int(vecs.shape[1])
            self.params = {"metric": "cosine"}

        def __len__(self) -> int:
            return int(self.vecs.shape[0])

        def save(self, path: str) -> None:
            Path(path).write_bytes(b"EPZ")

        def search(self, q: np.ndarray, k: int = 5):
            return np.zeros((1, 1), dtype=np.int64), np.zeros((1, 1), dtype=np.float32)

    class _Mod:
        class Index:
            @classmethod
            def load(cls, path: str):
                raise FileNotFoundError

        def build(self, vecs: np.ndarray, metric: str = "cosine", recall: float = 0.98):
            return _Idx(vecs)

    repo = tmp_path / "epzrepo"
    (repo / "src").mkdir(parents=True)
    f = repo / "src" / "a.py"
    f.write_text("def alpha():\n    return 1\n\ndef beta():\n    return 2\n", encoding="utf-8")

    with LocalEngine(
        repo, assets_dir=ASSETS, persist_cache=True, ann="epzero", ann_threshold=1
    ) as eng:
        eng._ann_backend = _Mod()
        eng.sync()
        first_epz = list(cache_dir.glob("*.epz"))
        assert len(first_epz) == 1

        f.write_text(
            "def alpha():\n    return 100\n\ndef beta():\n    return 200\n", encoding="utf-8"
        )
        eng.sync(force_refresh=True)
        second_epz = list(cache_dir.glob("*.epz"))
        assert len(second_epz) == 1
        assert second_epz[0].name != first_epz[0].name


def test_daemon_rejects_negative_content_length(tmp_path: Path) -> None:
    (tmp_path / "a.py").write_text("def foo():\n    return 1\n", encoding="utf-8")
    hub = WorkspaceHub({"demo": tmp_path}, assets_dir=ASSETS, use_semantic=False)
    server = make_http_server(hub, host="127.0.0.1", port=0)
    port = server.server_address[1]
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    try:
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/locate",
            data=b"",
            headers={"Content-Length": "-5", "Content-Type": "application/json"},
            method="POST",
        )
        with pytest.raises(urllib.error.HTTPError) as exc:
            urllib.request.urlopen(req, timeout=5)
        assert exc.value.code == 400
    finally:
        server.shutdown()
        server.server_close()
        hub.close()


def test_listwise_hardening_and_file_hit_propagation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # raw_decode handles trailing/leading prose and multiple brace blocks
    parsed = _extract_json_object('Sure! {"order":[2,1],"recommended_count":1} note {extra}')
    assert parsed == {"order": [2, 1], "recommended_count": 1}

    # Booleans must NOT be accepted as ints in order/recommended_count/hypotheses
    cands = [
        {
            "id": "a.py::f1",
            "path": "a.py",
            "start_line": 1,
            "end_line": 2,
            "text": "def f1(): pass",
        },
        {
            "id": "b.py::f2",
            "path": "b.py",
            "start_line": 1,
            "end_line": 2,
            "text": "def f2(): pass",
        },
    ]
    cfg = ListwiseConfig(provider="gemini", model="gemini-2.0-flash", api_key="secret-key")
    res = rerank_listwise(
        "bug",
        cands,
        config=cfg,
        transport=lambda _c, _p: json.dumps(
            {
                "order": [True, 2, False, 1],
                "recommended_count": True,
                "hypotheses": [{"index": True, "reason": "bad"}, {"index": 2, "reason": "good"}],
            }
        ),
    )
    assert res is not None
    assert res.ordered_ids == ("b.py::f2", "a.py::f1")
    assert res.recommended_count == 2
    assert res.hypotheses == ({"id": "b.py::f2", "reason": "good"},)

    # IndexError / TypeError in transport degrades cleanly to None
    assert rerank_listwise("bug", cands, config=cfg, transport=lambda _c, _p: [][0]) is None

    # Gemini API key sent in x-goog-api-key header, never in URL query string
    captured: dict[str, object] = {}

    class _FakeResp:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self) -> bytes:
            return json.dumps(
                {"candidates": [{"content": {"parts": [{"text": '{"order":[2,1]}'}]}}]}
            ).encode()

    def _fake_urlopen(req, timeout=25.0):
        captured["url"] = req.full_url
        captured["headers"] = dict(req.header_items())
        return _FakeResp()

    monkeypatch.setattr(urllib.request, "urlopen", _fake_urlopen)
    res2 = rerank_listwise("bug", cands, config=cfg)
    assert res2 is not None and res2.ordered_ids == ("b.py::f2", "a.py::f1")
    assert "secret-key" not in str(captured["url"])
    headers_lower = {k.lower(): v for k, v in captured["headers"].items()}  # type: ignore[union-attr]
    assert headers_lower["x-goog-api-key"] == "secret-key"

    # Listwise reranking propagates new top hit into file_hits
    (tmp_path / "a.py").write_text("def alpha_fn():\n    return 'alpha'\n", encoding="utf-8")
    (tmp_path / "b.py").write_text("def beta_fn():\n    return 'beta'\n", encoding="utf-8")
    import allfather.rank.listwise as lw_mod

    monkeypatch.setattr(
        lw_mod,
        "rerank_listwise",
        lambda q, head, **kw: lw_mod.ListwiseResult(
            ordered_ids=tuple(reversed([c["id"] for c in head])),
            recommended_count=1,
            hypotheses=(),
            provider="ollama",
            model="test",
        ),
    )
    with LocalEngine(tmp_path, assets_dir=ASSETS, use_semantic=False, persist_cache=False) as eng:
        base = eng.locate("alpha_fn bug")
        lw_res = eng.locate("alpha_fn bug", listwise=True)
        assert lw_res.stage == "listwise"
        assert lw_res.hits[0].id == base.hits[-1].id
        assert lw_res.files[0].path == lw_res.hits[0].path


def test_mcp_server_hardening_and_schema(tmp_path: Path) -> None:
    (tmp_path / "a.py").write_text("def fn():\n    return 1\n", encoding="utf-8")
    assert SERVER_INFO["version"] != "0.1.0"
    loc_schema = next(t for t in TOOL_SCHEMAS if t["name"] == "locate_bug")
    props = loc_schema["inputSchema"]["properties"]
    assert "boost_history" in props and "cluster" in props

    srv = MCPServer(tmp_path, assets_dir=ASSETS, use_semantic=False)
    try:
        # Missing "id" is treated as a notification -> None
        assert srv.handle_message({"jsonrpc": "2.0", "method": "initialized"}) is None
        # Non-dict message returns -32600
        err = srv.handle_message(["not", "an", "object"])
        assert err is not None and err["error"]["code"] == -32600
    finally:
        srv.engine.close()

    # Content-Length framing preserved on invalid JSON & bad Content-Length
    ping_body = b'{"jsonrpc":"2.0","id":7,"method":"ping"}'
    stream = io.BytesIO(
        b"Content-Length: abc\r\n\r\n"
        b"Content-Length: 5\r\n\r\n{bad!"
        + f"Content-Length: {len(ping_body)}\r\n\r\n".encode()
        + ping_body
    )
    out = io.BytesIO()
    import re

    serve_stdio(tmp_path, assets_dir=ASSETS, use_semantic=False, stdin=stream, stdout=out)
    raw_out = out.getvalue().decode("utf-8")
    assert len(re.findall(r"Content-Length: \d+\r\n\r\n", raw_out)) == 3
    assert '"code":-32600' in raw_out
    assert '"code":-32700' in raw_out
    assert '"id":7' in raw_out


def test_action_403_fallback_markdown_escape_and_cpp14_separator(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sys.path.insert(0, str(ROOT / "scripts"))
    import allfather_action as act

    # Pipe characters escaped in Markdown tables
    md = act.comment(
        "acme/repo",
        "abcdef1234567",
        "bug",
        [
            {
                "path": "src/a|b.py",
                "qualname": "op|or",
                "start_line": 1,
                "end_line": 2,
                "reasons": ["a|b"],
            }
        ],
        ["src/a|b.py"],
        1,
    )
    assert r"op\|or" in md
    assert r"a\|b" in md

    # HTTP 403 falls back cleanly to GITHUB_STEP_SUMMARY
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))

    def _raise_403(*_a, **_kw):
        raise urllib.error.HTTPError("https://api.github.com", 403, "Forbidden", {}, None)  # type: ignore[arg-type]

    monkeypatch.setattr(act, "github", _raise_403)
    assert act._upsert_comment("acme/repo", 12, "hello impact", "tok") is False
    assert "hello impact" in summary.read_text(encoding="utf-8")

    # C++14 digit separator is preserved in strip_comments_and_strings
    stripped = universal.strip_comments_and_strings(
        ["int cap = 1'000'000; // comment", "int mask = 0xFF'AA;"], "cpp"
    )
    assert "1'000'000" in stripped[0]
    assert "0xFF'AA" in stripped[1]


def test_cli_daemon_bypass_env_and_listwise_timeout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "app.py").write_text("def handle_req():\n    return 1\n", encoding="utf-8")
    calls: list[dict[str, object]] = []

    import allfather.daemon as daemon_mod

    def _fake_try(root, endpoint, payload, *, timeout=2.5):
        calls.append({"endpoint": endpoint, "timeout": timeout, "payload": payload})
        return None

    monkeypatch.setattr(daemon_mod, "try_daemon_call", _fake_try)
    monkeypatch.setenv("ALLFATHER_ANN", "exact")
    cli_main(["locate", "handle_req", "--path", str(tmp_path), "--json"])
    assert calls == []
    capsys.readouterr()

    monkeypatch.delenv("ALLFATHER_ANN")
    monkeypatch.delenv("ALLFATHER_ONNX_MODEL", raising=False)
    cli_main(["locate", "handle_req", "--path", str(tmp_path), "--listwise", "--json"])
    assert len(calls) == 1 and calls[0]["timeout"] == 35.0
    capsys.readouterr()


def test_benchmark_repo_counts_pure_insertion_commits(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _init_git_repo(tmp_path)
    src = tmp_path / "calc.py"
    src.write_text(
        "def divide(a, b):\n    return a / b\n",
        encoding="utf-8",
    )
    subprocess.run(["git", "add", "calc.py"], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-qm", "initial calc"], cwd=tmp_path, check=True)

    # Pure insertion (no removed lines!) inside `divide`
    src.write_text(
        "def divide(a, b):\n"
        "    if b == 0:\n"
        "        raise ZeroDivisionError('zero')\n"
        "    return a / b\n",
        encoding="utf-8",
    )
    subprocess.run(["git", "add", "calc.py"], cwd=tmp_path, check=True)
    subprocess.run(
        [
            "git",
            "commit",
            "-qm",
            "fix: guard zero divisor in divide function to prevent crash",
        ],
        cwd=tmp_path,
        check=True,
    )
    cli_main(
        [
            "benchmark-repo",
            "--path",
            str(tmp_path),
            "--assets",
            str(ASSETS),
            "--no-semantic",
            "--json",
        ]
    )
    report = json.loads(capsys.readouterr().out)
    assert report["commits_evaluated"] == 1
    assert report["function"]["hit@1"] == 1.0
