from __future__ import annotations

import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import scipy.sparse as sp

from allfather.diagnosis.probes import execute_probe_local
from allfather.index.chunker import chunk_file
from allfather.local import LocalEngine, LocalUnit, parse_search_query
from allfather.mcp import MCPServer
from allfather.parsing import symbols as multi
from allfather.rank.confidence import confidence_features

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "web" / "src" / "assets"


def _git(cwd: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=True,
    )
    return proc.stdout.strip()


def _make_multilang_git_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "polyrepo"
    (repo / "src").mkdir(parents=True)
    (repo / "tests").mkdir(parents=True)

    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.email", "dev@example.com")
    _git(repo, "config", "user.name", "Dev")

    (repo / "src" / "auth.py").write_text(
        """
API_VERSION = "v2"
DEFAULT_TIMEOUT = 30

def strip_auth_header(headers, same_host):
    if not same_host:
        headers.pop("Authorization", None)
    return headers

def handle_redirect(url, headers, same_host):
    # strip_auth_header mentioned in comment should not count as AST ref
    cleaned = strip_auth_header(headers, same_host)
    return open_connection(url, headers=cleaned)

def open_connection(url, headers=None):
    return url
""".lstrip(),
        encoding="utf-8",
    )
    (repo / "src" / "session.py").write_text(
        """
from src.auth import handle_redirect

def send_request(url, headers):
    return handle_redirect(url, headers, False)
""".lstrip(),
        encoding="utf-8",
    )
    (repo / "src" / "router.ts").write_text(
        """
import { validateToken } from "./token";

export const ROUTE_PREFIX = "/api/v2";

export function matchRoute(path: string, token: string): boolean {
  // if (fakeGuard) comment must not satisfy branch_guard
  if (!path.startsWith("/")) {
    return false;
  }
  return validateToken(token);
}
""".lstrip(),
        encoding="utf-8",
    )
    (repo / "src" / "token.ts").write_text(
        """
export function validateToken(token: string): boolean {
  return token.length > 8;
}
""".lstrip(),
        encoding="utf-8",
    )
    (repo / "src" / "server.go").write_text(
        """
package server

import "net/http"

type Server struct {
\taddr string
}

func (s *Server) Handle(w http.ResponseWriter) {
\ts.dispatch(w)
}

func (s *Server) dispatch(w http.ResponseWriter) {}
""".lstrip(),
        encoding="utf-8",
    )
    (repo / "src" / "client.rs").write_text(
        """
use crate::net::Pool;

pub struct Client;

impl Client {
    pub fn send(&self, ok: bool) -> bool {
        if !ok {
            return false;
        }
        self.flush()
    }
    fn flush(&self) -> bool { true }
}
""".lstrip(),
        encoding="utf-8",
    )
    (repo / "tests" / "test_auth.py").write_text(
        """
from src.auth import strip_auth_header

def test_strip_auth_header():
    assert strip_auth_header({"Authorization": "x"}, False) == {}
""".lstrip(),
        encoding="utf-8",
    )
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "initial commit")

    # Two commits where auth.py and session.py + test_auth.py co-change
    for i in range(2):
        (repo / "src" / "auth.py").write_text(
            (repo / "src" / "auth.py").read_text(encoding="utf-8") + f"\n# rev {i}\n",
            encoding="utf-8",
        )
        (repo / "src" / "session.py").write_text(
            (repo / "src" / "session.py").read_text(encoding="utf-8") + f"\n# rev {i}\n",
            encoding="utf-8",
        )
        (repo / "tests" / "test_auth.py").write_text(
            (repo / "tests" / "test_auth.py").read_text(encoding="utf-8") + f"\n# rev {i}\n",
            encoding="utf-8",
        )
        _git(repo, "commit", "-qam", f"fix auth redirect handling #{i}")

    return repo


def test_multilang_call_sites_imports_and_chunker():
    ts_src = b'import { x } from "./util";\nexport function run() { return x.go(); }\n'
    ts_chunks = {c.qualname: c for c in chunk_file(ts_src, "a.ts")}
    assert "go" in ts_chunks["run"].calls
    assert multi.extract_imports(multi.parse(ts_src, "typescript"), "typescript") == ["./util"]

    go_src = b'package p\nimport "fmt"\nfunc f() { fmt.Println(helper()) }\nfunc helper() int { return 1 }\n'
    go_chunks = {c.qualname: c for c in chunk_file(go_src, "a.go")}
    assert {"Println", "helper"} <= set(go_chunks["f"].calls)

    rs_src = b"use crate::a::B;\nfn f(b: B) { b.send(); B::new(); }\n"
    rs_chunks = {c.qualname: c for c in chunk_file(rs_src, "a.rs")}
    assert {"send", "new"} <= set(rs_chunks["f"].calls)

    java_src = b"import java.util.List;\nclass A { void f() { new Helper(); run(); } }\n"
    java_chunks = {c.qualname: c for c in chunk_file(java_src, "A.java")}
    assert {"Helper", "run"} <= set(java_chunks["A.f"].calls)


def test_confidence_entropy_no_nan_on_extreme_spread():
    scores = np.array([1000.0, 0.0, -1000.0])
    X = np.zeros((3, 33), dtype=np.float32)
    feats = confidence_features(scores, X, chars=120)
    assert np.isfinite(feats).all()


def test_reference_limit_defers_snippet_reads(tmp_path: Path, monkeypatch):
    (tmp_path / "z.py").write_text("def run():\n    run()\n")
    unit = SimpleNamespace(path="z.py", start_line=1, end_line=2, qualname="run", id="z.py::run")
    view = SimpleNamespace(
        units=[unit],
        refs_by_file={
            "a.py": [("run", i, "call") for i in range(1, 501)],
            "z.py": [("run", 2, "call"), ("run", 1, "reference")],
        },
    )
    engine = SimpleNamespace(root=tmp_path, sync=lambda **kwargs: (view, 0))
    reads = []
    read_text = Path.read_text

    def record(path, **kwargs):
        reads.append(path.name)
        return read_text(path, **kwargs)

    monkeypatch.setattr(Path, "read_text", record)
    result = LocalEngine.find_references(engine, "z.py::run", limit=2)
    assert result["total"] == 502 and result["truncated"]
    assert [r["kind"] for r in result["references"]] == ["definition", "call"]
    assert result["references"][1]["enclosing"] == "z.py::run"
    assert reads == ["z.py"]


def test_structured_search_keeps_call_directions_and_stable_ties():
    # Two definitions of run, two graph callers, and one unresolved textual call.
    units = [
        LocalUnit(str(i), path, name, "function", 1, 2, "pass", calls, b"")
        for i, (path, name, calls) in enumerate(
            [
                ("z.py", "A.run", ()),
                ("z.py", "B.run", ()),
                ("a.py", "start", ()),
                ("a.py", "next", ()),
                ("b.py", "external", ("RUN",)),
            ]
        )
    ]
    graph = sp.csr_matrix(([1, 1], ([2, 3], [0, 1])), shape=(5, 5))
    view = SimpleNamespace(
        units=units,
        module_units=[],
        graph=graph,
        graph_csc=graph.tocsc(),
        id_to_row={u.id: i for i, u in enumerate(units)},
    )
    engine = SimpleNamespace(sync=lambda **kw: (view, 0.0))
    limited = LocalEngine.search_code(engine, "calls:run", top_k_results=1)
    assert limited["total_matched"] == 3
    assert [hit["id"] for hit in limited["hits"]] == ["2"]
    full = LocalEngine.search_code(engine, "calls:run")
    assert [hit["id"] for hit in full["hits"]] == ["2", "3", "4"]
    assert limited["hits"] == full["hits"][:1]
    reverse = LocalEngine.search_code(engine, "calledby:next")
    assert [hit["id"] for hit in reverse["hits"]] == ["1"]
    assert not LocalEngine.search_code(engine, "calledby:absent")["hits"]


def test_dual_mode_search_references_cochange_and_diff_impact(tmp_path: Path):
    repo = _make_multilang_git_repo(tmp_path)
    engine = LocalEngine(repo, assets_dir=ASSETS, persist_cache=False)

    # 1. Multi-language call graph works in TypeScript, Go, and Rust (not just Python!)
    ts_cal = engine.call_neighbors("src/router.ts::matchRoute")
    assert ts_cal is not None
    assert any(c["id"] == "src/token.ts::validateToken" for c in ts_cal["callees"])

    go_cal = engine.call_neighbors("src/server.go::Server.Handle")
    assert go_cal is not None
    assert any(c["id"] == "src/server.go::Server.dispatch" for c in go_cal["callees"])

    rs_cal = engine.call_neighbors("src/client.rs::Client.send")
    assert rs_cal is not None
    assert any(c["id"] == "src/client.rs::Client.flush" for c in rs_cal["callees"])

    # 2. Dual-mode structured search: filters, regex, calls:, imports:, and module-level code
    parsed = parse_search_query("lang:ts path:src calls:validateToken /startsWith/")
    assert parsed.langs == ("typescript", "tsx")
    assert parsed.calls == ("validatetoken",)
    assert parsed.regex_pattern == "startsWith"

    res_ts = engine.search_code("lang:ts calls:validateToken")
    assert [h["id"] for h in res_ts["hits"]] == ["src/router.ts::matchRoute"]

    res_mod = engine.search_code("kind:module /ROUTE_PREFIX/")
    assert len(res_mod["hits"]) == 1
    assert res_mod["hits"][0]["id"] == "src/router.ts::<module>"

    res_imp = engine.search_code("imports:token")
    assert any(h["path"] == "src/router.ts" for h in res_imp["hits"])

    # 3. AST-accurate find_references ignores comments!
    refs = engine.find_references("strip_auth_header")
    assert refs["total"] >= 3
    # Comment line in handle_redirect must NOT appear in AST refs
    assert not any("mentioned in comment" in r["snippet"] for r in refs["references"])
    assert any(r["kind"] == "definition" and r["path"] == "src/auth.py" for r in refs["references"])
    assert any(r["kind"] == "call" and r["path"] == "src/auth.py" for r in refs["references"])

    # 4. Co-change neighbors + import graph + related tests
    co = engine.co_change_neighbors("src/auth.py")
    assert any(c["path"] == "src/session.py" for c in co["co_changes"])
    assert any(t["path"] == "tests/test_auth.py" for t in co["related_tests"])
    assert "src/session.py" in co["imported_by"]
    assert co["fix_churn_365d"] >= 2

    # 5. Diff impact on uncommitted edit to src/auth.py
    auth = repo / "src" / "auth.py"
    auth.write_text(
        auth.read_text(encoding="utf-8").replace(
            'headers.pop("Authorization", None)',
            'headers.pop("Authorization", None); headers.pop("Proxy-Authorization", None)',
        ),
        encoding="utf-8",
    )
    impact = engine.diff_impact()
    assert any(s["id"] == "src/auth.py::strip_auth_header" for s in impact["modified_symbols"])
    assert any(c["id"] == "src/auth.py::handle_redirect" for c in impact["impacted_callers"])
    assert any(f["path"] == "src/session.py" for f in impact["likely_forgotten_co_changes"])
    assert any(t["path"] == "tests/test_auth.py" for t in impact["recommended_tests"])


def test_tree_sitter_multilang_probes_and_9_mcp_tools(tmp_path: Path):
    repo = _make_multilang_git_repo(tmp_path)

    # Branch guard on TypeScript ignores comment `// if (fakeGuard)` and sees real `if (!path.startsWith`
    p_fake = execute_probe_local(
        repo,
        {
            "id": "p_fake",
            "kind": "branch_guard",
            "path": "src/router.ts",
            "description": "Ensure comment does not count as branch guard",
            "params": {"symbol": "matchRoute", "guard_token": "fakeGuard"},
        },
    )
    assert p_fake["status"] == "ok"
    assert p_fake["observation"] == "unguarded"

    p_real = execute_probe_local(
        repo,
        {
            "id": "p_real",
            "kind": "branch_guard",
            "path": "src/router.ts",
            "description": "Detect real startsWith guard in TS",
            "params": {"symbol": "matchRoute", "guard_token": "startsWith"},
        },
    )
    assert p_real["observation"] == "guarded"

    p_call_ts = execute_probe_local(
        repo,
        {
            "id": "p_call_ts",
            "kind": "call_site",
            "path": "src/router.ts",
            "description": "Detect AST call to validateToken inside matchRoute",
            "params": {"callee": "validateToken", "within_symbol": "matchRoute"},
        },
    )
    assert p_call_ts["observation"] == "calls:1"

    p_rs_guard = execute_probe_local(
        repo,
        {
            "id": "p_rs",
            "kind": "branch_guard",
            "path": "src/client.rs",
            "description": "Detect Rust if !ok guard",
            "params": {"symbol": "Client.send", "guard_token": "ok"},
        },
    )
    assert p_rs_guard["observation"] == "guarded"

    # MCP server exposes all 9 tools and serves them cleanly
    server = MCPServer(repo, assets_dir=ASSETS)
    tools = server.handle_message({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    assert tools is not None
    names = {t["name"] for t in tools["result"]["tools"]}
    assert {
        "locate_bug",
        "search_code",
        "inspect_symbol",
        "find_references",
        "call_neighbors",
        "co_change_neighbors",
        "diff_impact",
        "run_probe",
        "repo_status",
    } <= names

    sc = server.handle_message(
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {"name": "search_code", "arguments": {"query": "lang:go sym:Handle"}},
        }
    )
    assert sc is not None and not sc["result"]["isError"]
    data = json.loads(sc["result"]["content"][0]["text"])
    assert data["hits"][0]["id"] == "src/server.go::Server.Handle"
