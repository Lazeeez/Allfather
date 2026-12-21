from __future__ import annotations

import json
from pathlib import Path

import pytest

from allfather.diagnosis.probes import execute_probe_local
from allfather.index.chunker import MODULE, chunk_file
from allfather.local import LocalEngine
from allfather.mcp import MCPServer
from allfather.parsing import universal

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "web" / "src" / "assets"


def test_detect_language_and_tiers_across_ecosystem():
    assert universal.language_tier("src/app.py") == 1
    assert universal.language_tier("src/engine.cpp") == 2
    assert universal.language_tier("Sources/Auth.swift") == 2
    assert universal.language_tier("lib/session.rb") == 2
    assert universal.language_tier("contracts/Vault.sol") == 2
    assert universal.language_tier("Dockerfile") == 2
    assert universal.language_tier("Makefile") == 2
    assert universal.language_tier("infra/main.tf") == 2
    assert universal.language_tier("shaders/blur.wgsl") == 3
    assert universal.language_tier("config/routes.yaml") == 3
    assert universal.detect_language("package-lock.json") is None
    assert universal.detect_language("assets/logo.png") is None
    assert universal.detect_language("dist/app.min.js") is None


def test_tier2_structural_extraction_across_15_languages():
    samples: list[tuple[str, str, set[str]]] = [
        (
            "src/auth.cpp",
            '#include "token.hpp"\nclass AuthService {\npublic:\n  bool verify(int x) {\n    return checkToken(x);\n  }\n};\nint helper(int a) {\n  return a + 1;\n}\n',
            {"AuthService", "AuthService.verify", "helper"},
        ),
        (
            "src/Order.cs",
            "using System;\npublic class OrderService {\n  public void Process(int id) {\n    Validate(id);\n  }\n}\n",
            {"OrderService", "OrderService.Process"},
        ),
        (
            "src/Router.kt",
            "class Router {\n  fun dispatch(path: String): Boolean {\n    return match(path)\n  }\n}\n",
            {"Router", "Router.dispatch"},
        ),
        (
            "Sources/Client.swift",
            "struct HttpClient {\n  func send(req: String) -> Bool {\n    return connect(req)\n  }\n}\n",
            {"HttpClient", "HttpClient.send"},
        ),
        (
            "lib/billing.rb",
            'require_relative "./tax"\nclass Invoice\n  def charge(amount)\n    apply_tax(amount)\n  end\nend\n',
            {"Invoice", "Invoice.charge"},
        ),
        (
            "src/Controller.php",
            "<?php\nclass UserController {\n  public function login($req) {\n    return verify($req);\n  }\n}\n",
            {"UserController", "UserController.login"},
        ),
        (
            "src/App.scala",
            "object Engine {\n  def run(args: List[String]): Int = {\n    parse(args)\n  }\n}\n",
            {"Engine", "Engine.run"},
        ),
        (
            "lib/widget.dart",
            "class ThemeState {\n  bool toggle(bool dark) {\n    return !dark;\n  }\n}\n",
            {"ThemeState", "ThemeState.toggle"},
        ),
        (
            "lib/cache.ex",
            "defmodule CacheStore do\n  def fetch(key) do\n    lookup(key)\n  end\nend\n",
            {"CacheStore", "CacheStore.fetch"},
        ),
        (
            "src/alloc.zig",
            "pub const Arena = struct {\n  pub fn reset(self: *Arena) void {\n    clear(self);\n  }\n};\n",
            {"Arena", "Arena.reset"},
        ),
        (
            "scripts/deploy.sh",
            "#!/usr/bin/env bash\ndeploy_release() {\n  run_checks\n}\n",
            {"deploy_release"},
        ),
        (
            "lua/init.lua",
            "local function setup(opts)\n  apply(opts)\nend\n",
            {"setup"},
        ),
        (
            "contracts/Vault.sol",
            "contract Vault {\n  function withdraw(uint amount) external {\n    transfer(amount);\n  }\n}\n",
            {"Vault", "Vault.withdraw"},
        ),
        (
            "db/schema.sql",
            "CREATE TABLE accounts (id INT);\nCREATE FUNCTION get_balance(uid INT) RETURNS INT AS $$ SELECT 1; $$ LANGUAGE sql;\n",
            {"accounts", "get_balance"},
        ),
        (
            "infra/main.tf",
            'resource "aws_s3_bucket" "logs" {\n  bucket = "app-logs"\n}\n',
            {"resource.aws_s3_bucket.logs"},
        ),
        (
            "src/Button.vue",
            "<template><button /></template>\n<script setup>\nfunction handleClick() {\n  emitClick();\n}\n</script>\n",
            {"handleClick"},
        ),
    ]
    for path, src, expected in samples:
        chunks = [c for c in chunk_file(src.encode("utf-8"), path) if c.kind != MODULE]
        got = {c.qualname for c in chunks}
        assert expected <= got, f"{path}: expected {expected} in {got}"


def test_universal_local_engine_search_callgraph_refs_probes_and_mcp(tmp_path: Path):
    (tmp_path / "src").mkdir()
    (tmp_path / "tests").mkdir()

    (tmp_path / "src" / "token.hpp").write_text(
        "bool validateJwtToken(int len) {\n  return len > 16;\n}\n",
        encoding="utf-8",
    )
    (tmp_path / "src" / "gateway.cpp").write_text(
        '#include "token.hpp"\n'
        "class ApiGateway {\n"
        "public:\n"
        "  bool authorize(int len) {\n"
        "    // if (fakeGuard) validateJwtToken(0)\n"
        "    if (len <= 0) {\n"
        "      return false;\n"
        "    }\n"
        "    return validateJwtToken(len);\n"
        "  }\n"
        "};\n",
        encoding="utf-8",
    )
    (tmp_path / "lib").mkdir()
    (tmp_path / "lib" / "billing.rb").write_text(
        "class Billing\n"
        "  def calculate_fee(total)\n"
        "    round_currency(total)\n"
        "  end\n"
        "  def round_currency(v)\n"
        "    v\n"
        "  end\n"
        "end\n",
        encoding="utf-8",
    )
    (tmp_path / "config.yaml").write_text(
        "server:\n  port: 8080\n  retry_limit: 5\n  auth_mode: strict\n",
        encoding="utf-8",
    )
    (tmp_path / "tests" / "gateway_test.cpp").write_text(
        "void test_authorize() {}\n",
        encoding="utf-8",
    )

    engine = LocalEngine(tmp_path, assets_dir=ASSETS, persist_cache=False)

    # 1. Status detects C++, Ruby, and Tier-3 YAML (excluding C++ test file by default!)
    st = engine.status()
    assert st["files_indexed"] == 4
    assert st["languages"]["cpp"] == 2
    assert st["languages"]["ruby"] == 1
    assert st["languages"]["yaml"] == 1

    # 2. Bug localization works seamlessly on a C++ + Ruby + YAML repo
    loc = engine.locate("ApiGateway authorize fails when validateJwtToken receives empty length")
    assert loc.hits[0].path in {"src/gateway.cpp", "src/token.hpp"}
    assert any(t["path"] == "tests/gateway_test.cpp" for t in loc.related_tests)

    # 3. Cross-file C++ call graph and Ruby same-file call graph both resolve!
    cpp_cal = engine.call_neighbors("src/gateway.cpp::ApiGateway.authorize")
    assert cpp_cal is not None
    assert any(c["id"] == "src/token.hpp::validateJwtToken" for c in cpp_cal["callees"])

    rb_cal = engine.call_neighbors("lib/billing.rb::Billing.calculate_fee")
    assert rb_cal is not None
    assert any(c["id"] == "lib/billing.rb::Billing.round_currency" for c in rb_cal["callees"])

    # 4. #include resolution builds import graph for C++
    co = engine.co_change_neighbors("src/gateway.cpp")
    assert "src/token.hpp" in co["imports"]

    # 5. Comment-immune find_references skips commented call in gateway.cpp
    refs = engine.find_references("validateJwtToken")
    assert not any("fakeGuard" in r["snippet"] for r in refs["references"])
    assert any(r["kind"] == "call" and r["path"] == "src/gateway.cpp" for r in refs["references"])

    # 6. Structured code search filters work on C++, Ruby, and Tier-3 YAML
    res_cpp = engine.search_code("lang:cpp calls:validateJwtToken")
    assert [h["id"] for h in res_cpp["hits"]] == ["src/gateway.cpp::ApiGateway.authorize"]

    res_yaml = engine.search_code("lang:yaml /retry_limit/")
    assert len(res_yaml["hits"]) == 1 and res_yaml["hits"][0]["path"] == "config.yaml"

    # 7. Comment-immune Tier-2 probes in C++
    p_fake = execute_probe_local(
        tmp_path,
        {
            "id": "p_fake",
            "kind": "branch_guard",
            "path": "src/gateway.cpp",
            "description": "Commented guard must not match",
            "params": {"symbol": "ApiGateway.authorize", "guard_token": "fakeGuard"},
        },
    )
    assert p_fake["observation"] == "unguarded"

    p_real = execute_probe_local(
        tmp_path,
        {
            "id": "p_real",
            "kind": "branch_guard",
            "path": "src/gateway.cpp",
            "description": "Real len guard matches",
            "params": {"symbol": "ApiGateway.authorize", "guard_token": "len"},
        },
    )
    assert p_real["observation"] == "guarded"

    # 8. MCP search_code works on Ruby via lang:rb
    server = MCPServer(tmp_path, assets_dir=ASSETS)
    reply = server.handle_message(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": "search_code", "arguments": {"query": "lang:rb sym:calculate*"}},
        }
    )
    assert reply is not None and not reply["result"]["isError"]
    payload = json.loads(reply["result"]["content"][0]["text"])
    assert payload["hits"][0]["id"] == "lib/billing.rb::Billing.calculate_fee"


def test_universal_tracebacks_and_confidence_guard(tmp_path: Path) -> None:
    from allfather.parsing.universal import extract_universal_mentions

    gdb = (
        "#0  0x00007f in ApiGateway::authorize (len=0) at src/gateway.cpp:14\n"
        "#1  0x00007e in main () at src/main.cpp:42\n"
    )
    frames_cpp, paths_cpp = extract_universal_mentions(gdb)
    assert frames_cpp == [("src/main.cpp", "main"), ("src/gateway.cpp", "authorize")]
    assert "src/gateway.cpp" in paths_cpp

    cs = "   at Billing.RefundService.ApplyCredit(Int32 id) in src/RefundService.cs:line 77\n"
    assert extract_universal_mentions(cs)[0] == [("src/RefundService.cs", "ApplyCredit")]

    rb = "\tfrom lib/billing.rb:12:in `calculate_fee'\n"
    assert extract_universal_mentions(rb)[0] == [("lib/billing.rb", "calculate_fee")]

    php = "#0 app/Auth.php(31): Auth\\Verifier->checkToken()\n"
    assert extract_universal_mentions(php)[0] == [("app/Auth.php", "checkToken")]

    # Tier-2 repo marks confidence_calibrated=False and emits an honest guidance note
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "gateway.cpp").write_text(
        "class ApiGateway {\n  bool authorize(int len) {\n    return len > 0;\n  }\n};\n",
        encoding="utf-8",
    )
    (tmp_path / "src" / "other.cpp").write_text(
        "int helper(int x) {\n  return x + 1;\n}\n",
        encoding="utf-8",
    )
    engine = LocalEngine(tmp_path, assets_dir=ASSETS, persist_cache=False)
    loc = engine.locate(gdb)
    assert loc.hits[0].path == "src/gateway.cpp"
    assert loc.diagnostics.confidence_calibrated is False
    assert "calibration" in loc.diagnostics.guidance.lower()


def test_local_ce_reranker_and_file_watcher(tmp_path: Path) -> None:
    import time

    (tmp_path / "src").mkdir()
    for name in ("alpha", "beta", "delta", "epsilon", "zeta"):
        (tmp_path / "src" / f"{name}.py").write_text(
            f"def {name}_handler(req):\n    return req\n",
            encoding="utf-8",
        )

    class _FakeCE:
        def score(self, query: str, texts: list[str]) -> list[float]:
            return [10.0 if "beta_handler" in t else -5.0 for t in texts]

    engine = LocalEngine(
        tmp_path, assets_dir=ASSETS, persist_cache=False, rerank_adapter=Path("fake-adapter")
    )
    engine._ce = _FakeCE()
    engine._ce_loaded = True

    loc = engine.locate("handler issue")
    assert loc.stage == "rerank"
    assert loc.hits[0].qualname == "beta_handler"
    assert loc.diagnostics.confidence_calibrated is True

    # Background watcher picks up a new function written to disk
    engine.start_watcher(interval=0.25)
    try:
        assert engine.status()["watcher_running"] is True
        (tmp_path / "src" / "gamma.py").write_text(
            "def gamma_fresh_symbol(x):\n    return x * 2\n",
            encoding="utf-8",
        )
        # Clear file-list cache TTL by waiting for watcher tick (>2s) or forcing cache expiry
        engine._file_list_cache.clear()
        found = False
        for _ in range(30):
            view = engine._view
            if view is not None and any(u.qualname == "gamma_fresh_symbol" for u in view.units):
                found = True
                break
            time.sleep(0.1)
        assert found, "watcher should automatically reindex new files"
    finally:
        engine.stop_watcher()
        assert engine.status()["watcher_running"] is False
        assert engine.status()["watcher_backend"] == "none"


def test_native_watchfiles_backend_when_available(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import sys
    import time
    import types

    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "app.py").write_text("def init_app():\n    return 1\n", encoding="utf-8")

    # Simulate an installed `watchfiles` module yielding one change batch then waiting on stop_event.
    fake_wf = types.ModuleType("watchfiles")
    triggered = []

    def _fake_watch(root: Path, *, stop_event=None, debounce=200, watch_filter=None):
        changed = tmp_path / "src" / "live_added.py"
        changed.write_text("def live_hot_reload_fn():\n    return 42\n", encoding="utf-8")
        assert watch_filter is None or watch_filter(1, str(changed)) is True
        assert watch_filter is None or watch_filter(1, str(tmp_path / ".git" / "index")) is False
        triggered.append(debounce)
        yield {(1, str(changed))}
        while stop_event is not None and not stop_event.is_set():
            stop_event.wait(0.05)

    fake_wf.watch = _fake_watch  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "watchfiles", fake_wf)

    engine = LocalEngine(tmp_path, assets_dir=ASSETS, persist_cache=False)
    backend = engine.start_watcher(interval=1.0, prefer_native=True)
    try:
        assert backend == "watchfiles"
        assert engine.status()["watcher_backend"] == "watchfiles"
        found = False
        for _ in range(30):
            if engine._view is not None and any(
                u.qualname == "live_hot_reload_fn" for u in engine._view.units
            ):
                found = True
                break
            time.sleep(0.05)
        assert found and triggered
    finally:
        engine.stop_watcher()
        assert engine.status()["watcher_backend"] == "none"
