from __future__ import annotations

import io
import json
import os
import sys
from pathlib import Path

import pytest

from allfather.diagnosis.episode import investigate
from allfather.diagnosis.policy import State
from allfather.diagnosis.probes import (
    ProbeValidationError,
    execute_probe_local,
    validate_two_stage_proposal,
)
from allfather.eval.anchoring import AgentOutcome, compare_conditions, summarize_condition
from allfather.local import LocalEngine, format_context_pack
from allfather.mcp import MCPServer, serve_stdio

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "web" / "src" / "assets"


def _make_sample_repo(tmp_path: Path) -> Path:
    (tmp_path / "src").mkdir()
    (tmp_path / "tests").mkdir()
    (tmp_path / "src" / "auth.py").write_text(
        """
import re

SUFFIX_RE = r"\\.docx?$"

def strip_auth_header(headers, same_host):
    if not same_host:
        headers.pop("Authorization", None)
    return headers

def handle_redirect(url, headers, same_host):
    cleaned = strip_auth_header(headers, same_host)
    return open_connection(url, headers=cleaned)

def open_connection(url, headers=None):
    return open(url, "r")
""".lstrip(),
        encoding="utf-8",
    )
    (tmp_path / "src" / "router.ts").write_text(
        """
export function matchRoute(path: string): boolean {
  if (!path.startsWith("/")) {
    return false;
  }
  return path.length > 1;
}
""".lstrip(),
        encoding="utf-8",
    )
    (tmp_path / "tests" / "test_auth.py").write_text(
        """
def test_strip_auth_header():
    assert True
""".lstrip(),
        encoding="utf-8",
    )
    return tmp_path


def test_local_engine_incremental_locate_inspect_and_context_pack(tmp_path: Path):
    repo = _make_sample_repo(tmp_path)
    engine = LocalEngine(repo, assets_dir=ASSETS)

    query = (
        "Bug: handle_redirect drops the Authorization header when redirecting across hosts. "
        "Please check strip_auth_header in src/auth.py."
    )
    res = engine.locate(query, top_k_results=5, include_text=True)
    assert res.stage == "semantic"
    assert res.files_indexed == 2
    assert res.units_indexed >= 4
    assert res.hits[0].path == "src/auth.py"
    assert res.hits[0].qualname in {"strip_auth_header", "handle_redirect"}
    assert res.diagnostics.confidence is not None
    assert res.diagnostics.confidence_band in {"high", "medium", "low"}
    assert res.diagnostics.guidance

    pack = format_context_pack(res, query, max_functions=3)
    assert "# Allfather Localization Context Pack" in pack
    assert "src/auth.py" in pack

    # Second call with no file changes reuses all files without reparsing.
    st1 = engine.status()
    assert st1["files_reparsed"] == 0
    assert st1["files_reused"] == 2

    # Editing one file incrementally reparses only that file.
    router = repo / "src" / "router.ts"
    router.write_text(
        router.read_text(encoding="utf-8")
        + "\nexport function normalizePath(p: string) { return p.trim(); }\n",
        encoding="utf-8",
    )
    os.utime(router, (router.stat().st_atime + 2, router.stat().st_mtime + 2))
    st2 = engine.status()
    assert st2["files_reparsed"] == 1
    assert st2["files_reused"] == 1

    inspected = engine.inspect_symbol("src/auth.py::handle_redirect")
    assert inspected is not None
    assert "src/auth.py::strip_auth_header" in inspected["callees"]

    neighbors = engine.call_neighbors("src/auth.py::strip_auth_header")
    assert neighbors is not None
    assert any(c["id"] == "src/auth.py::handle_redirect" for c in neighbors["callers"])


def test_mcp_server_tools_and_stdio_framing(tmp_path: Path):
    repo = _make_sample_repo(tmp_path)
    server = MCPServer(repo, assets_dir=ASSETS)

    init = server.handle_message({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
    assert init is not None and init["result"]["serverInfo"]["name"] == "allfather"

    tools = server.handle_message({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    assert tools is not None
    tool_names = {t["name"] for t in tools["result"]["tools"]}
    assert {
        "locate_bug",
        "inspect_symbol",
        "call_neighbors",
        "run_probe",
        "repo_status",
    } <= tool_names

    loc = server.handle_message(
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {
                "name": "locate_bug",
                "arguments": {"query": "strip_auth_header drops Authorization header", "top_k": 3},
            },
        }
    )
    assert loc is not None and not loc["result"]["isError"]
    data = json.loads(loc["result"]["content"][0]["text"])
    assert data["hits"][0]["path"] == "src/auth.py"

    # Framed Content-Length stdio round-trip
    req = json.dumps({"jsonrpc": "2.0", "id": 9, "method": "ping"}).encode("utf-8")
    framed_in = io.BytesIO(f"Content-Length: {len(req)}\r\n\r\n".encode("ascii") + req)
    framed_out = io.BytesIO()
    assert serve_stdio(repo, assets_dir=ASSETS, stdin=framed_in, stdout=framed_out) == 0
    raw_out = framed_out.getvalue().decode("utf-8")
    assert "Content-Length:" in raw_out
    assert '"id":9' in raw_out


def test_typed_diagnostic_probes_and_two_stage_contract(tmp_path: Path):
    repo = _make_sample_repo(tmp_path)

    # 1. regex_probe extracts literal regex from source and evaluates on inputs (RAGFlow #18649 pattern)
    p_regex = execute_probe_local(
        repo,
        {
            "id": "p_suffix",
            "kind": "regex_probe",
            "path": "src/auth.py",
            "description": "Test extracted suffix regex against doc, docx, and pdf",
            "params": {
                "source_regex": r"docx",
                "test_inputs": ["a.doc", "a.docx", "a.pdf"],
            },
        },
    )
    assert p_regex["status"] == "ok"
    assert p_regex["observation"] == "match:a.doc,a.docx|miss:a.pdf"

    # 2. call_site checks missing encoding keyword (Immich #31075 pattern)
    p_call = execute_probe_local(
        repo,
        {
            "id": "p_open",
            "kind": "call_site",
            "path": "src/auth.py",
            "description": "Check whether open() passes explicit encoding keyword",
            "params": {
                "callee": "open",
                "within_symbol": "open_connection",
                "keyword": "encoding",
            },
        },
    )
    assert p_call["status"] == "ok"
    assert p_call["observation"] == "none_pass:encoding"

    # 3. ast_symbol + branch_guard + text_pattern
    p_sym = execute_probe_local(
        repo,
        {
            "id": "p_sig",
            "kind": "ast_symbol",
            "path": "src/auth.py",
            "description": "Inspect strip_auth_header signature",
            "params": {"symbol": "strip_auth_header", "check": "signature"},
        },
    )
    assert p_sym["observation"] == "args:headers,same_host"

    p_guard = execute_probe_local(
        repo,
        {
            "id": "p_guard",
            "kind": "branch_guard",
            "path": "src/auth.py",
            "description": "Check same_host guard in strip_auth_header",
            "params": {"symbol": "strip_auth_header", "guard_token": "same_host"},
        },
    )
    assert p_guard["observation"] == "guarded"

    p_txt = execute_probe_local(
        repo,
        {
            "id": "p_ts",
            "kind": "text_pattern",
            "path": "src/router.ts",
            "description": "Check startsWith check in TypeScript router",
            "params": {"pattern": r"startsWith"},
        },
    )
    assert p_txt["observation"] == "present"

    # Path traversal is rejected safely
    bad = execute_probe_local(
        repo,
        {
            "id": "p_bad",
            "kind": "text_pattern",
            "path": "../secret.txt",
            "description": "attempt escape",
            "params": {"pattern": "x"},
        },
    )
    assert bad["status"] == "invalid_probe"

    # Two-stage proposal validation + sequential investigation replay
    stage1 = {
        "issue": "open_connection fails with UnicodeDecodeError on non-UTF8 locale",
        "hypotheses": [
            {"id": "h1", "claim": "open() omits encoding keyword", "evidence_ids": ["e1"]},
            {
                "id": "h2",
                "claim": "same_host guard missing in strip_auth_header",
                "evidence_ids": ["e1"],
            },
        ],
    }
    stage2 = {
        "probes": [
            {
                "id": "p_open",
                "kind": "call_site",
                "path": "src/auth.py",
                "description": "Check encoding keyword on open()",
                "params": {
                    "callee": "open",
                    "within_symbol": "open_connection",
                    "keyword": "encoding",
                },
                "estimated_seconds": 0.2,
                "predictions": {"h1": "none_pass:encoding", "h2": "all_pass:encoding"},
            },
            {
                "id": "p_guard",
                "kind": "branch_guard",
                "path": "src/auth.py",
                "description": "Check same_host guard",
                "params": {"symbol": "strip_auth_header", "guard_token": "same_host"},
                "estimated_seconds": 0.2,
                "predictions": {"h1": "guarded", "h2": "unguarded"},
            },
        ]
    }
    bundle = validate_two_stage_proposal(
        stage1, stage2, allowed_paths={"src/auth.py"}, allowed_evidence_ids={"e1"}
    )
    assert bundle["discriminating"] is True

    by_id = {p["id"]: p for p in bundle["probes"]}
    episode = investigate(
        State.from_dict(bundle["state"]),
        lambda action, _timeout: {
            "status": "ok",
            "outcome": execute_probe_local(repo, by_id[action.id])["observation"],
        },
        budget_seconds=5.0,
        policy="gini",
    )
    assert episode["stop"] == "single_consistent_hypothesis"
    assert episode["beliefs"]["h1"] == pytest.approx(1.0)

    # Non-discriminating probe is flagged
    bad_stage2 = {
        "probes": [
            {**stage2["probes"][0], "predictions": {"h1": "same", "h2": "same"}},
            stage2["probes"][1],
        ]
    }
    flagged = validate_two_stage_proposal(
        stage1, bad_stage2, allowed_paths={"src/auth.py"}, allowed_evidence_ids={"e1"}
    )
    assert flagged["discriminating"] is False
    assert flagged["non_discriminating_probes"] == ["p_open"]

    with pytest.raises(ProbeValidationError):
        validate_two_stage_proposal(
            stage1, stage2, allowed_paths={"other.py"}, allowed_evidence_ids={"e1"}
        )


def test_anchoring_metrics_and_open_agent_localizer_modes(tmp_path: Path):
    sys.path.insert(0, str(ROOT / "scripts"))
    import allfather_action
    import open_agent

    repo = _make_sample_repo(tmp_path)
    engine = LocalEngine(repo, assets_dir=ASSETS)

    assert len(open_agent.tools_for_mode("none")) == 4
    assert len(open_agent.tools_for_mode("raw_tool")) == 7
    assert len(open_agent.tools_for_mode("calibrated_probe_tool")) == 8

    telem: dict = {}
    raw_reply = json.loads(
        open_agent.call_tool(
            repo,
            "locate_bug",
            json.dumps({"query": "strip_auth_header Authorization redirect"}),
            engine=engine,
            localizer_mode="raw_tool",
            telemetry=telem,
        )
    )
    assert "diagnostics" not in raw_reply
    assert raw_reply["hits"][0]["path"] == "src/auth.py"
    assert telem["localizer_calls"] == 1

    cal_reply = json.loads(
        open_agent.call_tool(
            repo,
            "locate_bug",
            json.dumps({"query": "strip_auth_header Authorization redirect in src/auth.py"}),
            engine=engine,
            localizer_mode="calibrated_tool",
            telemetry=telem,
        )
    )
    assert "diagnostics" in cal_reply
    assert "guidance" in cal_reply["diagnostics"]

    probe_reply = json.loads(
        open_agent.call_tool(
            repo,
            "run_probe",
            json.dumps(
                {
                    "id": "p1",
                    "kind": "text_pattern",
                    "path": "src/auth.py",
                    "description": "check Authorization",
                    "params": {"pattern": "Authorization"},
                }
            ),
            engine=engine,
            localizer_mode="calibrated_probe_tool",
            telemetry=telem,
        )
    )
    assert probe_reply["observation"] == "present"
    assert telem["probe_calls"] == 1

    # Anchoring comparison metrics
    raw_outcomes = [
        AgentOutcome("i1", "r1", True, ("a::f",), 4, 1000, 200, True, ("a::f",), "high"),
        AgentOutcome("i2", "r1", False, ("wrong::x",), 5, 1500, 300, False, ("wrong::x",), "low"),
        AgentOutcome("i3", "r2", False, ("wrong::y",), 6, 1600, 300, False, ("wrong::y",), "low"),
    ]
    cal_outcomes = [
        AgentOutcome("i1", "r1", True, ("a::f",), 3, 900, 150, True, ("a::f",), "high"),
        AgentOutcome("i2", "r1", True, ("gold::g",), 8, 2000, 400, False, ("wrong::x",), "low"),
        AgentOutcome("i3", "r2", True, ("gold::h",), 7, 1800, 350, False, ("wrong::y",), "low"),
    ]
    summary_raw = summarize_condition(raw_outcomes)
    assert summary_raw["anchoring_failure_rate"] == 1.0
    cmp = compare_conditions(raw_outcomes, cal_outcomes)
    assert cmp["on_localizer_misses"]["rescues"] == 2
    assert cmp["on_localizer_misses"]["harms"] == 0

    # GitHub Action local workspace ranking + deep line-link comment
    hits, files, units, sure, guidance = allfather_action.rank_workspace(
        repo,
        "handle_redirect drops Authorization header in src/auth.py",
        top=3,
    )
    assert units >= 4
    body = allfather_action.comment(
        "owner/repo",
        "deadbeef1234567",
        "handle_redirect drops Authorization",
        hits,
        files,
        units,
        sure,
        guidance,
    )
    assert "#L" in body
    assert "| # | Function | File | Signals |" in body
