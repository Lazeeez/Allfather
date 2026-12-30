from __future__ import annotations

import json
import subprocess
import sys
import threading
import urllib.request
from pathlib import Path

import numpy as np

from allfather.daemon import WorkspaceHub, make_http_server, parse_repo_specs
from allfather.init_setup import run_init
from allfather.local import LocalEngine
from allfather.mcp import MCPServer
from allfather.rank.listwise import ListwiseConfig, rerank_listwise
from allfather.search.onnx_dense import OnnxDenseEncoder

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "web" / "src" / "assets"


def test_mcp_get_context_pack_includes_neighbor_signatures_and_budget(tmp_path: Path) -> None:
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "auth.py").write_text(
        "def verify_jwt(token: str) -> bool:\n"
        "    return len(token) > 10\n\n"
        "def authorize_request(req):\n"
        "    return verify_jwt(req.token)\n",
        encoding="utf-8",
    )
    (tmp_path / "src" / "routes.py").write_text(
        "from src.auth import authorize_request\n\n"
        "def handle_checkout(req):\n"
        "    if not authorize_request(req):\n"
        "        raise PermissionError('denied')\n"
        "    return 'ok'\n",
        encoding="utf-8",
    )

    server = MCPServer(tmp_path, assets_dir=ASSETS)
    tools_reply = server.handle_message({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    assert tools_reply is not None
    names = [t["name"] for t in tools_reply["result"]["tools"]]
    assert len(names) == 10
    assert "get_context_pack" in names

    call_reply = server.handle_message(
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {
                "name": "get_context_pack",
                "arguments": {
                    "query": "authorize_request rejects valid token in verify_jwt",
                    "max_tokens": 1800,
                },
            },
        }
    )
    assert call_reply is not None and not call_reply["result"]["isError"]
    pack = json.loads(call_reply["result"]["content"][0]["text"])
    assert pack["budget_tokens"] == 1800
    assert pack["estimated_tokens"] > 0
    assert "authorize_request" in pack["markdown"]
    assert "1-Hop Neighbor Signatures" in pack["markdown"] or "handle_checkout" in pack["markdown"]


def test_allfather_init_merges_existing_configs_and_rules_idempotently(tmp_path: Path) -> None:
    # Seed an existing .mcp.json with another server to verify non-destructive merge.
    (tmp_path / ".mcp.json").write_text(
        json.dumps({"mcpServers": {"other": {"command": "node", "args": ["srv.js"]}}}),
        encoding="utf-8",
    )
    dry = run_init(tmp_path, targets=["claude", "cursor", "vscode", "codex"], dry_run=True)
    assert dry["dry_run"] is True
    assert not (tmp_path / ".cursor" / "mcp.json").exists()

    out = run_init(
        tmp_path,
        targets=["claude", "cursor", "vscode", "codex", "windsurf"],
        rules=True,
    )
    assert len(out["files"]) == 5

    claude_cfg = json.loads((tmp_path / ".mcp.json").read_text(encoding="utf-8"))
    assert "other" in claude_cfg["mcpServers"]
    assert claude_cfg["mcpServers"]["allfather"]["command"] == "uvx"
    assert "--watch" in claude_cfg["mcpServers"]["allfather"]["args"]

    vscode_cfg = json.loads((tmp_path / ".vscode" / "mcp.json").read_text(encoding="utf-8"))
    assert vscode_cfg["servers"]["allfather"]["type"] == "stdio"

    codex_toml = (tmp_path / ".codex" / "config.toml").read_text(encoding="utf-8")
    assert "[mcp_servers.allfather]" in codex_toml

    agents_md = (tmp_path / "AGENTS.md").read_text(encoding="utf-8")
    assert "get_context_pack" in agents_md

    # Running init a second time must not duplicate the rules block or Codex table.
    run_init(tmp_path, targets=["codex"], rules=True)
    assert (tmp_path / "AGENTS.md").read_text(encoding="utf-8").count(
        "<!-- allfather:start -->"
    ) == 1
    assert (tmp_path / ".codex" / "config.toml").read_text(encoding="utf-8").count(
        "[mcp_servers.allfather]"
    ) == 1


def test_multi_repo_daemon_http_endpoints(tmp_path: Path) -> None:
    r1 = tmp_path / "api"
    r2 = tmp_path / "web"
    (r1 / "src").mkdir(parents=True)
    (r2 / "src").mkdir(parents=True)
    (r1 / "src" / "billing.py").write_text(
        "def charge_invoice(amount):\n    return round(amount * 1.07, 2)\n",
        encoding="utf-8",
    )
    (r2 / "src" / "checkout.ts").write_text(
        "export function submitCheckout(total: number) {\n  return total > 0;\n}\n",
        encoding="utf-8",
    )

    specs = parse_repo_specs([f"api={r1}", f"web={r2}"])
    hub = WorkspaceHub(specs, assets_dir=ASSETS, use_semantic=False)
    server = make_http_server(hub, host="127.0.0.1", port=0)
    port = server.server_address[1]
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=5) as resp:
            health = json.loads(resp.read().decode("utf-8"))
        assert health["status"] == "ok"
        assert health["repos"] == ["api", "web"]

        def post(path: str, payload: dict) -> dict:
            req = urllib.request.Request(
                f"http://127.0.0.1:{port}{path}",
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"},
            )
            with urllib.request.urlopen(req, timeout=5) as r:
                return json.loads(r.read().decode("utf-8"))

        fed_loc = post("/locate", {"query": "charge_invoice rounding error"})
        assert fed_loc["federated"] is True
        assert fed_loc["hits"][0]["repo"] == "api"
        assert fed_loc["hits"][0]["qualname"] == "charge_invoice"

        fed_q = post("/query", {"query": "lang:ts sym:submitCheckout"})
        assert fed_q["federated"] is True
        assert fed_q["hits"][0]["repo"] == "web"

        pack = post("/context-pack", {"repo": "api", "query": "charge_invoice", "max_tokens": 1200})
        assert pack["repo"] == "api"
        assert "charge_invoice" in pack["markdown"]
    finally:
        server.shutdown()
        server.server_close()
        hub.close()


def test_listwise_reranker_and_fallback() -> None:
    cands = [
        {
            "id": "a.py::alpha",
            "path": "a.py",
            "start_line": 1,
            "end_line": 4,
            "text": "def alpha(): pass",
        },
        {
            "id": "b.py::beta",
            "path": "b.py",
            "start_line": 1,
            "end_line": 4,
            "text": "def beta(): pass",
        },
        {
            "id": "c.py::gamma",
            "path": "c.py",
            "start_line": 1,
            "end_line": 4,
            "text": "def gamma(): pass",
        },
    ]
    cfg = ListwiseConfig(provider="ollama", model="qwen2.5-coder:7b")

    def fake_transport(_cfg: ListwiseConfig, _prompt: str) -> str:
        return json.dumps(
            {
                "order": [2, 3, 1],
                "recommended_count": 2,
                "hypotheses": [{"index": 2, "reason": "beta drops auth header on retry"}],
            }
        )

    res = rerank_listwise("auth header dropped", cands, config=cfg, transport=fake_transport)
    assert res is not None
    assert res.ordered_ids == ("b.py::beta", "c.py::gamma", "a.py::alpha")
    assert res.recommended_count == 2
    assert res.hypotheses[0]["id"] == "b.py::beta"

    # Malformed LLM output degrades safely to None.
    assert rerank_listwise("bug", cands, config=cfg, transport=lambda _c, _p: "not json") is None


def test_onnx_dense_encoder_and_local_engine_integration(tmp_path: Path) -> None:
    class _FakeInput:
        def __init__(self, name: str) -> None:
            self.name = name

    class _FakeEnc:
        def __init__(self, text: str) -> None:
            self.ids = [1, 2]
            self.attention_mask = [1, 1]
            self.text = text

    class _FakeTok:
        def encode_batch(self, texts: list[str]) -> list[_FakeEnc]:
            return [_FakeEnc(t) for t in texts]

    class _FakeSess:
        def get_inputs(self):
            return [_FakeInput("input_ids"), _FakeInput("attention_mask")]

        def run(self, _out, feeds):
            n, seq = feeds["input_ids"].shape
            return [np.ones((n, seq, 4), dtype=np.float32)]

    enc = OnnxDenseEncoder(tmp_path, session=_FakeSess(), tokenizer=_FakeTok())
    vecs = enc.encode(["def foo(): pass", "def bar(): pass"])
    assert vecs.shape == (2, 4)
    assert np.allclose(np.linalg.norm(vecs, axis=1), 1.0, atol=1e-5)

    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "svc.py").write_text(
        "def process_order(x):\n    return x\n", encoding="utf-8"
    )
    eng = LocalEngine(tmp_path, assets_dir=ASSETS, persist_cache=False, onnx_model=tmp_path)
    eng._onnx = enc
    eng._onnx_loaded = True
    loc = eng.locate("process_order fails")
    assert loc.hits[0].qualname == "process_order"


def test_git_similar_commits_and_pr_action_comment(tmp_path: Path) -> None:
    sys.path.insert(0, str(ROOT / "scripts"))
    import allfather_action as act

    def git(*args: str) -> None:
        subprocess.run(["git", *args], cwd=tmp_path, check=True, capture_output=True)

    git("init")
    git("config", "user.email", "dev@example.com")
    git("config", "user.name", "Dev")
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "token.py").write_text(
        "def validate_jwt(tok):\n    return len(tok) > 5\n", encoding="utf-8"
    )
    (tmp_path / "src" / "session.py").write_text(
        "from src.token import validate_jwt\n\ndef check_session(tok):\n    return validate_jwt(tok)\n",
        encoding="utf-8",
    )
    git("add", ".")
    git("commit", "-m", "fix: prevent empty JWT crash in validate_jwt")

    engine = LocalEngine(tmp_path, assets_dir=ASSETS, persist_cache=False)
    loc = engine.locate("empty JWT crash inside validate_jwt")
    assert loc.similar_commits
    assert "validate_jwt" in loc.similar_commits[0]["subject"]

    md = act.pr_impact_comment(
        "acme/app",
        "1234567890abcdef",
        42,
        {
            "changed_files": [{"path": "src/token.py", "status": "modified"}],
            "impacted_callers": [
                {
                    "id": "src/session.py::check_session",
                    "path": "src/session.py",
                    "start_line": 3,
                    "calls_modified": ["src/token.py::validate_jwt"],
                }
            ],
            "impacted_importers": [{"path": "src/session.py"}],
            "likely_forgotten_co_changes": [
                {
                    "path": "src/config.py",
                    "co_changed_with": "src/token.py",
                    "shared_commits": 4,
                    "confidence": 0.8,
                }
            ],
            "recommended_tests": [
                {"path": "tests/test_token.py", "reasons": ["matching test name"]}
            ],
            "query_ms": 12.3,
        },
    )
    assert "Allfather PR Impact" in md
    assert "Likely Forgotten Co-Changes" in md
    assert "src/config.py" in md
    assert "check_session" in md
    assert "https://allfather.dev/acme/app/pull/42" in md


def test_parallel_cold_indexing_is_deterministic_and_thread_safe(tmp_path: Path) -> None:
    (tmp_path / "src").mkdir()
    # Create 30 mixed-language files (> 24 threshold) to exercise ThreadPoolExecutor path.
    for i in range(10):
        (tmp_path / "src" / f"mod_{i:02d}.py").write_text(
            f"def py_worker_{i}(x):\n    return x + {i}\n", encoding="utf-8"
        )
        (tmp_path / "src" / f"svc_{i:02d}.ts").write_text(
            f"export function tsWorker{i}(n: number) {{ return n + {i}; }}\n", encoding="utf-8"
        )
        (tmp_path / "src" / f"engine_{i:02d}.cpp").write_text(
            f"int cpp_worker_{i}(int n) {{ return n + {i}; }}\n", encoding="utf-8"
        )

    eng1 = LocalEngine(tmp_path, assets_dir=ASSETS, use_semantic=False, persist_cache=False)
    view1, _ = eng1.sync()
    eng2 = LocalEngine(tmp_path, assets_dir=ASSETS, use_semantic=False, persist_cache=False)
    view2, _ = eng2.sync()

    assert len(view1.files) == 30
    assert view1.files == view2.files
    assert [u.id for u in view1.units] == [u.id for u in view2.units]
    res = eng1.locate("tsWorker7 fails on negative input")
    assert res.hits[0].qualname == "tsWorker7"


def test_cli_doctor_json_reports_assets_and_mcp(tmp_path: Path, capsys) -> None:
    from allfather.cli import main as cli_main

    cli_main(["doctor", "--path", str(tmp_path), "--assets", str(ASSETS), "--json"])
    before = json.loads(capsys.readouterr().out)
    assert before["ok"] is True
    assert before["assets"]["ranker.json"]["present"] is True
    assert before["mcp_clients"] == []
    assert any("allfather init" in h for h in before["hints"])

    run_init(tmp_path, targets=["claude"])
    cli_main(["doctor", "--path", str(tmp_path), "--assets", str(ASSETS), "--json"])
    after = json.loads(capsys.readouterr().out)
    assert "claude" in after["mcp_clients"]


def test_pace_scripts_helpers_and_lf_line_endings() -> None:
    sys.path.insert(0, str(ROOT / "scripts"))
    import pace_anchoring_eval as ae
    import pace_listwise_eval as lw
    import tier2_benchmark as t2

    rows = [
        {
            "id": "i1",
            "gold_functions": ["a.py::bug"],
            "baseline_top10": ["b.py::ok", "a.py::bug"],
            "listwise_top10": ["a.py::bug", "b.py::ok"],
            "recommended_count": 1,
        },
        {
            "id": "i2",
            "gold_functions": ["c.py::fix"],
            "baseline_top10": ["c.py::fix", "d.py::other"],
            "listwise_top10": ["c.py::fix", "d.py::other"],
            "recommended_count": 1,
        },
    ]
    summary = lw.summarize_predictions(rows)
    assert summary["n"] == 2
    assert summary["listwise"]["hit@1"] == 1.0
    assert summary["baseline"]["hit@1"] == 0.5
    assert summary["paired_deltas"]["hit@1"]["delta"] > 0

    anchoring_report = ae._build_report(
        {
            "none": {
                "i1": {
                    "id": "i1",
                    "repo": "acme/app",
                    "gold_functions": ["a.py::bug"],
                    "answer": {"functions": [{"file": "b.py", "name": "ok"}]},
                    "turns": 6,
                    "usage": {"prompt_tokens": 2000, "completion_tokens": 300},
                }
            },
            "calibrated_tool": {
                "i1": {
                    "id": "i1",
                    "repo": "acme/app",
                    "gold_functions": ["a.py::bug"],
                    "answer": {"functions": [{"file": "a.py", "name": "bug"}]},
                    "turns": 3,
                    "usage": {"prompt_tokens": 900, "completion_tokens": 150},
                    "initial_top_k": ["a.py::bug", "b.py::ok"],
                    "initial_band": "high",
                }
            },
        }
    )
    assert anchoring_report["conditions"]["calibrated_tool"]["hit_rate"] == 1.0
    assert "calibrated_tool_vs_none" in anchoring_report["comparisons"]

    cal = t2.fit_platt_calibration(
        [0.9, 0.85, 0.8, 0.75, 0.7, 0.25, 0.2, 0.15, 0.1, 0.05],
        [1, 1, 1, 1, 1, 0, 0, 0, 0, 0],
    )
    assert cal["n"] == 10
    assert cal["calibrated_brier"] <= cal["raw_brier"] + 1e-6

    for rel in (
        "cluster/research/listwise_vllm.sbatch",
        "cluster/research/anchoring_agent.sbatch",
        "cluster/research/tier2_calibration.sbatch",
        "cluster/research/submit_all.sh",
        "cluster/node_local.sh",
    ):
        raw = (ROOT / rel).read_bytes()
        assert b"\r\n" not in raw, f"{rel} has CRLF line endings; Slurm requires LF"
        assert raw.startswith(b"#!/"), f"{rel} missing shebang"

    from allfather.local import _apply_tier2_platt

    # Negative Platt intercept corrects Tier-2 overconfidence cleanly while remaining monotonic.
    assert 0.0 < _apply_tier2_platt(0.2) < _apply_tier2_platt(0.5) < _apply_tier2_platt(0.8) < 1.0
    assert _apply_tier2_platt(0.5) < 0.5


def test_cpp_and_csharp_advanced_universal_parsing_and_header_linking(tmp_path: Path) -> None:
    from allfather.parsing.universal import extract_universal_symbols

    cpp_src = (
        "template <typename Context, typename T>\n"
        "FMT_CONSTEXPR auto BasicFormatter<Char>::format_value(\n"
        "    Context& ctx,\n"
        "    const T& value) noexcept(true) -> decltype(ctx.out()) {\n"
        "  return ctx.out();\n"
        "}\n\n"
        "class Buffer {\n"
        "public:\n"
        "  explicit Buffer(size_t n)\n"
        "      : size_(n) {\n"
        "  }\n"
        "  ~Buffer() {\n"
        "  }\n"
        "  friend std::ostream& operator<<(std::ostream& os, const Buffer& b) {\n"
        "    return os;\n"
        "  }\n"
        "};\n"
    )
    cpp_syms = {
        s.qualname
        for s in extract_universal_symbols(cpp_src.encode("utf-8"), "include/fmt/format.h", "cpp")
    }
    assert "BasicFormatter.format_value" in cpp_syms
    assert "Buffer.Buffer" in cpp_syms
    assert "Buffer.~Buffer" in cpp_syms
    assert "Buffer.operator<<" in cpp_syms

    cs_src = (
        "public static partial class StringHumanizer\n"
        "{\n"
        "    [MethodImpl(MethodImplOptions.AggressiveInlining)]\n"
        "    public static TTarget MapValue<TSource, TTarget>(\n"
        "        TSource source,\n"
        "        bool strict = true)\n"
        "        where TTarget : class\n"
        "    {\n"
        "        return default;\n"
        "    }\n\n"
        "    public static string Humanize(this string input) => input.Trim();\n"
        "}\n"
    )
    cs_syms = {
        s.qualname
        for s in extract_universal_symbols(cs_src.encode("utf-8"), "src/Humanizer.cs", "csharp")
    }
    assert "StringHumanizer.MapValue" in cs_syms
    assert "StringHumanizer.Humanize" in cs_syms

    # Header <-> implementation sibling linking across include/ and src/
    (tmp_path / "include" / "fmt").mkdir(parents=True)
    (tmp_path / "src").mkdir()
    (tmp_path / "include" / "fmt" / "format.h").write_text(cpp_src, encoding="utf-8")
    (tmp_path / "src" / "format.cc").write_text(
        "int write_buffer(int x) {\n  return x + 1;\n}\n", encoding="utf-8"
    )
    eng = LocalEngine(tmp_path, assets_dir=ASSETS, use_semantic=False, persist_cache=False)
    view, _ = eng.sync()
    assert "include/fmt/format.h" in view.imports_by_file["src/format.cc"]
    assert "src/format.cc" in view.imported_by_file["include/fmt/format.h"]


def test_epzero_ann_backend_and_local_engine_integration(tmp_path: Path) -> None:
    from allfather.search.epzero_index import EpzeroVectorIndex

    class _FakeEpzIndex:
        def __init__(self, vecs: np.ndarray, metric: str = "cosine") -> None:
            self.vecs = vecs.copy()
            self.dim = int(vecs.shape[1])
            self.params = {"metric": metric}
            self.saved_to: str | None = None

        def __len__(self) -> int:
            return int(self.vecs.shape[0])

        def search(self, queries: np.ndarray, k: int = 10):
            sims = queries @ self.vecs.T
            order = np.argsort(-sims, axis=1)[:, :k]
            dists = 1.0 - np.take_along_axis(sims, order, axis=1)
            return order.astype(np.int64), dists.astype(np.float32)

        def save(self, path: str) -> None:
            self.saved_to = path
            Path(path).write_bytes(b"EPZ")

    class _FakeEpzMod:
        def __init__(self) -> None:
            self.built = 0
            self.loaded = 0
            self.last: _FakeEpzIndex | None = None
            mod_ref = self

            class _Index:
                @classmethod
                def load(cls, path: str):
                    assert Path(path).is_file()
                    mod_ref.loaded += 1
                    return mod_ref.last

            self.Index = _Index

        def build(self, vecs: np.ndarray, metric: str = "cosine", recall: float = 0.95):
            self.built += 1
            self.last = _FakeEpzIndex(vecs, metric=metric)
            return self.last

        def auto_maintain(self, index, *, dry_run: bool):
            assert index is self.last
            return {"dry_run": dry_run, "ok": True}

    mod = _FakeEpzMod()
    rng = np.random.default_rng(7)
    vecs = rng.standard_normal((16, 8)).astype(np.float32)
    vecs /= np.linalg.norm(vecs, axis=1, keepdims=True)
    idx = EpzeroVectorIndex.build(vecs, recall=0.98, backend=mod)
    assert idx is not None and mod.built == 1
    epz_file = tmp_path / "vec.epz"
    assert idx.save(epz_file) is True
    loaded_idx = EpzeroVectorIndex.load(epz_file, size=16, dim=8, recall=0.98, backend=mod)
    assert loaded_idx is not None and mod.loaded == 1
    got_i, got_s = loaded_idx.search(vecs[3], k=5, vectors=vecs)
    assert int(got_i[0]) == 3 and got_s[0] > 0.99
    assert idx.maintain(dry_run=True)["ok"] is True

    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "payments.py").write_text(
        "def verify_charge(amount: float) -> bool:\n    return amount > 0\n\n"
        "def refund_invoice(inv_id: str) -> str:\n    return f'refunded:{inv_id}'\n",
        encoding="utf-8",
    )
    eng = LocalEngine(
        tmp_path,
        assets_dir=ASSETS,
        persist_cache=False,
        ann="epzero",
        ann_threshold=1,
    )
    eng._ann_backend = mod
    st = eng.status()
    assert st["ann_backend"] == "epzero"
    loc = eng.locate("refund_invoice fails to return refunded string")
    assert loc.hits[0].qualname == "refund_invoice"


def test_trigram_inverted_index_prefilters_regex_search(tmp_path: Path) -> None:
    from allfather.search.trigram import TrigramIndex

    docs = [f"def helper_{i}(x):\n    return x + {i}\n" for i in range(80)]
    docs[37] = "def decrypt_session_cookie(raw_token):\n    return verify_hmac_sig(raw_token)\n"
    t_idx = TrigramIndex(docs)
    cands = t_idx.candidates_for_regex(r"(verify_hmac_sig|missing_fn)\s*\(")
    assert cands == {37}
    assert t_idx.candidates_for_regex(r"\d+") is None  # zero-false-negative fallback

    (tmp_path / "src").mkdir()
    for i in range(70):
        body = (
            "def decrypt_session_cookie(raw):\n    return verify_hmac_sig(raw)\n"
            if i == 33
            else f"def worker_{i}(v):\n    return v * {i}\n"
        )
        (tmp_path / "src" / f"m_{i:02d}.py").write_text(body, encoding="utf-8")

    eng = LocalEngine(tmp_path, assets_dir=ASSETS, use_semantic=False, persist_cache=False)
    res = eng.search_code("/verify_hmac_sig\\s*\\(/")
    assert res["trigram_prefiltered"] is True
    assert res["total_matched"] == 1
    assert res["hits"][0]["qualname"] == "decrypt_session_cookie"


def test_transparent_daemon_client_and_vimgrep_format(tmp_path: Path, monkeypatch, capsys) -> None:
    from allfather.cli import main as cli_main
    from allfather.daemon import register_daemon, unregister_daemon

    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "auth.py").write_text(
        "def verify_session_token(tok: str) -> bool:\n"
        "    return len(tok) > 12\n\n"
        "def handle_login(tok: str) -> bool:\n"
        "    return verify_session_token(tok)\n",
        encoding="utf-8",
    )

    reg_path = tmp_path / "daemon.json"
    monkeypatch.setenv("ALLFATHER_DAEMON_REGISTRY", str(reg_path))

    hub = WorkspaceHub({"app": tmp_path}, assets_dir=ASSETS, use_semantic=False)
    server = make_http_server(hub, host="127.0.0.1", port=0)
    port = server.server_address[1]
    url = f"http://127.0.0.1:{port}"
    register_daemon(url, {"app": tmp_path})
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    try:
        # CLI locate transparently hits the warm daemon and emits vimgrep format!
        cli_main(["locate", "--path", str(tmp_path), "--format", "vimgrep", "verify_session_token"])
        loc_out = capsys.readouterr().out.strip().splitlines()
        assert loc_out and loc_out[0].startswith("src/auth.py:1:1:verify_session_token")

        # CLI query vimgrep format
        cli_main(
            ["query", "--path", str(tmp_path), "--format", "vimgrep", "/verify_session_token/"]
        )
        qry_out = capsys.readouterr().out.strip().splitlines()
        assert any("src/auth.py:" in ln and ":1:" in ln for ln in qry_out)

        # CLI refs vimgrep format
        cli_main(["refs", "--path", str(tmp_path), "--format", "vimgrep", "verify_session_token"])
        ref_out = capsys.readouterr().out.strip().splitlines()
        assert any(ln.startswith("src/auth.py:5:1:") for ln in ref_out)

        # CLI doctor detects the live daemon!
        cli_main(["doctor", "--path", str(tmp_path), "--assets", str(ASSETS), "--json"])
        doc = json.loads(capsys.readouterr().out)
        assert doc["daemon"]["url"] == url
        assert doc["daemon"]["mounted_repo"] == "app"
    finally:
        unregister_daemon(url)
        server.shutdown()
        server.server_close()
        hub.close()
    assert not reg_path.exists()


def test_multiview_maxsim_history_boost_cluster_and_benchmark_repo(tmp_path: Path, capsys) -> None:
    from allfather.cli import main as cli_main
    from allfather.parsing.tier2_ast import installed_tier2_grammars
    from allfather.search.epzero_index import EpzeroMultiVectorIndex

    # 1. Multi-vector MaxSim scoring
    q = np.array([1.0, 0.0, 0.0, 0.0], dtype=np.float32)
    mv = EpzeroMultiVectorIndex.build(
        [
            np.array([[0.1, 0.9, 0.0, 0.0], [0.95, 0.05, 0.0, 0.0]], dtype=np.float32),
            np.array([[0.2, 0.8, 0.0, 0.0]], dtype=np.float32),
        ]
    )
    scores = mv.maxsim_scores(q)
    assert scores[0] > 0.9 and scores[0] > scores[1]

    # 2. Optional Tier-2 AST helper returns a list cleanly + GPU sbatch has LF endings
    assert isinstance(installed_tier2_grammars(), list)
    gpu_sbatch = (ROOT / "cluster" / "research" / "tier2_gpu_rerank.sbatch").read_bytes()
    assert b"\r\n" not in gpu_sbatch and gpu_sbatch.startswith(b"#!/")

    # 3. End-to-end `allfather benchmark-repo --json` + boost_history + cluster on a real git repo
    def git(*args: str) -> None:
        subprocess.run(["git", *args], cwd=tmp_path, check=True, capture_output=True)

    git("init")
    git("config", "user.email", "dev@example.com")
    git("config", "user.name", "Dev")
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "cache.py").write_text(
        "def evict_expired_keys(store, now):\n"
        "    # Long helper body to exercise multi-view signature recovery\n"
        + "    _ = 0\n" * 14
        + "    return [k for k, ts in store.items() if ts < now]\n",
        encoding="utf-8",
    )
    (tmp_path / "src" / "service.py").write_text(
        "from src.cache import evict_expired_keys\n\n"
        "def sweep_cache(store, now):\n"
        "    return evict_expired_keys(store, now)\n",
        encoding="utf-8",
    )
    git("add", ".")
    git("commit", "-m", "init: initial cache implementation")

    # Apply a bug-fix commit changing evict_expired_keys
    (tmp_path / "src" / "cache.py").write_text(
        "def evict_expired_keys(store, now):\n"
        "    # Long helper body to exercise multi-view signature recovery\n"
        + "    _ = 0\n" * 14
        + "    return [k for k, ts in store.items() if ts <= now]\n",
        encoding="utf-8",
    )
    git("add", ".")
    git("commit", "-m", "fix: evict_expired_keys boundary off-by-one when timestamp equals now")

    eng = LocalEngine(tmp_path, assets_dir=ASSETS, persist_cache=False, multi_view=True)
    loc = eng.locate(
        "evict_expired_keys off-by-one boundary when timestamp equals now",
        boost_history=True,
        cluster=True,
    )
    assert loc.hits[0].qualname == "evict_expired_keys"

    cli_main(
        [
            "benchmark-repo",
            "--path",
            str(tmp_path),
            "--assets",
            str(ASSETS),
            "--limit",
            "5",
            "--cluster",
            "--json",
        ]
    )
    rep = json.loads(capsys.readouterr().out)
    assert rep["commits_evaluated"] == 1
    assert rep["function"]["hit@1"] == 1.0
    assert rep["file"]["hit@1"] == 1.0


def test_stage3_ce_propagates_to_files_and_csharp_recall_upgrades(tmp_path: Path) -> None:
    from allfather.local import _enrich_universal_mentions
    from allfather.parsing.universal import extract_universal_symbols
    from allfather.rank.mentions import Mentions

    # 1. C# interface-to-concrete mention expansion (`IMapper` -> `Mapper`)
    m = _enrich_universal_mentions(
        Mentions.parse("IMapper throws NullReferenceException inside `ITypeMap`", multilang=True),
        "IMapper throws NullReferenceException inside `ITypeMap`",
    )
    assert "Mapper" in m.idents
    assert "TypeMap" in m.code_idents

    # 2. C# property bodies & expression-bodied properties
    cs_prop_src = (
        "namespace AutoMapper.Execution\n"
        "{\n"
        "    public class TypeMapPlanBuilder\n"
        "    {\n"
        "        public bool IsValid { get { return true; } }\n"
        '        public string Summary => "ok";\n'
        "    }\n"
        "}\n"
    )
    syms = {
        s.qualname
        for s in extract_universal_symbols(
            cs_prop_src.encode("utf-8"), "src/Execution/TypeMapPlanBuilder.cs", "csharp"
        )
    }
    assert any(s.endswith("TypeMapPlanBuilder.IsValid") for s in syms)
    assert any(s.endswith("TypeMapPlanBuilder.Summary") for s in syms)

    # 3. C# namespace `using` resolution + Stage-3 CE path-aware input & file propagation
    (tmp_path / "src" / "Execution").mkdir(parents=True)
    (tmp_path / "src" / "Execution" / "TypeMapPlanBuilder.cs").write_text(
        cs_prop_src, encoding="utf-8"
    )
    (tmp_path / "src" / "Mapper.cs").write_text(
        "using AutoMapper.Execution;\n"
        "public class Mapper {\n"
        "    public object Map(object src) {\n"
        "        return src;\n"
        "    }\n"
        "}\n",
        encoding="utf-8",
    )

    class _FakeDense:
        name = "fake-dense"
        dim = 4

        def encode_documents(self, texts: list[str]) -> np.ndarray:
            return np.array(
                [
                    [1.0, 0.0, 0.0, 0.0] if "TypeMapPlanBuilder" in t else [0.0, 1.0, 0.0, 0.0]
                    for t in texts
                ],
                dtype=np.float32,
            )

        def encode_query(self, text: str) -> np.ndarray:
            return np.array([1.0, 0.0, 0.0, 0.0], dtype=np.float32)

    univ_dir = tmp_path / "ce_universal"
    univ_dir.mkdir()
    eng = LocalEngine(
        tmp_path,
        assets_dir=ASSETS,
        persist_cache=False,
        rerank_adapter=univ_dir,
        dense_encoder=_FakeDense(),
    )
    view, _ = eng.sync()
    assert "src/Execution/TypeMapPlanBuilder.cs" in view.imports_by_file["src/Mapper.cs"]

    seen_docs: list[str] = []

    class _FakeCE:
        def score(self, query: str, docs: list[str]) -> np.ndarray:
            seen_docs.extend(docs)
            return np.array(
                [5.0 if "TypeMapPlanBuilder" in d else -5.0 for d in docs], dtype=np.float32
            )

    eng._ce = _FakeCE()
    eng._ce_loaded = True
    loc = eng.locate("IMapper fails to validate plan summary", cluster=True)
    assert loc.stage == "rerank"
    assert any(d.startswith("src/") for d in seen_docs)
    assert loc.files[0].path == "src/Execution/TypeMapPlanBuilder.cs"
    assert len(eng.dense_cache) == len(view.units)

    # 4. Universal CE sbatch LF check
    univ_sbatch = (ROOT / "cluster" / "research" / "train_universal_ce.sbatch").read_bytes()
    assert b"\r\n" not in univ_sbatch and univ_sbatch.startswith(b"#!/")


def test_daemon_cors_headers_and_persisted_snapshot_cache(tmp_path: Path, monkeypatch) -> None:
    cache_dir = tmp_path / "cache"
    monkeypatch.setenv("ALLFATHER_LOCAL_CACHE_DIR", str(cache_dir))

    repo = tmp_path / "mono"
    (repo / "src").mkdir(parents=True)
    for i in range(40):
        (repo / "src" / f"mod_{i:02d}.py").write_text(
            f"def handler_{i}(x):\n    return x + {i}\n", encoding="utf-8"
        )

    # First cold sync writes the compiled snapshot cache
    eng1 = LocalEngine(repo, assets_dir=ASSETS, use_semantic=False, persist_cache=True)
    view1, _ = eng1.sync()
    assert len(view1.units) == 40
    eng1.close()

    # Second cold LocalEngine hits the persisted compiled snapshot directly
    eng2 = LocalEngine(repo, assets_dir=ASSETS, use_semantic=False, persist_cache=True)
    view2, _ = eng2.sync()
    assert len(view2.units) == 40
    assert eng2._last_stats.get("snapshot_cache_hit") == 1
    eng2.close()

    # Changing ANN settings must invalidate both the persisted and in-memory views.
    eng3 = LocalEngine(
        repo, assets_dir=ASSETS, use_semantic=False, persist_cache=True, ann_threshold=1
    )
    view3, _ = eng3.sync()
    assert not eng3._last_stats.get("snapshot_cache_hit")
    eng3.ann_recall = 0.91
    assert eng3.sync()[0] is not view3
    eng3.close()

    # Daemon CORS allows allfather.dev & localhost, rejects untrusted external origins
    hub = WorkspaceHub({"mono": repo}, assets_dir=ASSETS, use_semantic=False)
    server = make_http_server(hub, host="127.0.0.1", port=0)
    port = server.server_address[1]
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    try:
        req_ok = urllib.request.Request(
            f"http://127.0.0.1:{port}/health",
            headers={"Origin": "https://allfather.dev"},
            method="OPTIONS",
        )
        with urllib.request.urlopen(req_ok, timeout=5) as resp:
            assert resp.status == 204
            assert resp.headers.get("Access-Control-Allow-Origin") == "https://allfather.dev"
            assert resp.headers.get("Access-Control-Allow-Private-Network") == "true"

        req_bad = urllib.request.Request(
            f"http://127.0.0.1:{port}/health",
            headers={"Origin": "https://evil.example.com"},
        )
        with urllib.request.urlopen(req_bad, timeout=5) as resp:
            assert resp.headers.get("Access-Control-Allow-Origin") is None
    finally:
        server.shutdown()
        server.server_close()
        hub.close()

    # Neovim drop-in plugin exists and uses vimgrep format
    nvim_lua = (ROOT / "contrib" / "nvim" / "allfather.lua").read_text(encoding="utf-8")
    assert "vimgrep" in nvim_lua and "AllfatherLocate" in nvim_lua
