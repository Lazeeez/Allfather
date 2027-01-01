from __future__ import annotations

import io
import json
import sys
from pathlib import Path

import pytest

from allfather import cli
from allfather.hooks import format_context_pack, run_preturn_hook, should_trigger_hook
from allfather.init_setup import run_init

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "web" / "src" / "assets"


def _make_sample_repo(repo: Path) -> Path:
    (repo / "src").mkdir(parents=True, exist_ok=True)
    (repo / "tests").mkdir(parents=True, exist_ok=True)
    (repo / "src" / "auth.py").write_text(
        "def strip_auth_header(headers, same_host):\n"
        "    if not same_host:\n"
        '        headers.pop("Authorization", None)\n'
        "    return headers\n\n"
        "def handle_redirect(url, headers, same_host):\n"
        "    cleaned = strip_auth_header(headers, same_host)\n"
        "    return dispatch_request(url, cleaned)\n\n"
        "def dispatch_request(url, headers):\n"
        "    return (url, headers)\n",
        encoding="utf-8",
    )
    (repo / "tests" / "test_auth.py").write_text(
        "from src.auth import strip_auth_header\n\n"
        "def test_strip_auth_header():\n"
        '    assert strip_auth_header({"Authorization": "tok"}, False) == {}\n',
        encoding="utf-8",
    )
    return repo


def test_should_trigger_hook_filters_trivial_and_slash_prompts() -> None:
    assert should_trigger_hook("") is False
    assert should_trigger_hook("   ") is False
    assert should_trigger_hook("hi") is False
    assert should_trigger_hook("Thanks!") is False
    assert should_trigger_hook("looks good, continue") is False
    assert should_trigger_hook("/help") is False
    assert should_trigger_hook("/compact this conversation please right now") is False
    assert should_trigger_hook("short bug") is False
    assert should_trigger_hook("acknowledgementsonlysingleword", min_chars=5) is False

    assert should_trigger_hook("Fix redirect dropping Authorization header on retry") is True
    assert should_trigger_hook("Investigate crash in src/auth.py::handle_redirect") is True


def test_format_context_pack_calibration_and_char_budget() -> None:
    assert format_context_pack({"hits": []}) == ""

    sample_result = {
        "diagnostics": {
            "confidence": 0.87,
            "confidence_band": "high",
            "confidence_calibrated": True,
        },
        "hits": [
            {
                "id": "src/auth.py::strip_auth_header",
                "path": "src/auth.py",
                "start_line": 1,
                "end_line": 4,
                "qualname": "strip_auth_header",
                "reasons": ["named in issue", "lexical match"],
                "callers": ["src/auth.py::handle_redirect"],
                "callees": [],
            },
            {
                "id": "src/auth.py::handle_redirect",
                "path": "src/auth.py",
                "start_line": 6,
                "end_line": 8,
                "qualname": "handle_redirect",
                "reasons": ["call graph"],
                "callers": [],
                "callees": ["src/auth.py::strip_auth_header", "src/auth.py::dispatch_request"],
            },
        ],
        "related_tests": [{"path": "tests/test_auth.py", "reasons": ["matching test name"]}],
    }

    pack = format_context_pack(sample_result, top_k=5, max_chars=2800)
    assert pack.startswith("<allfather-context>")
    assert pack.endswith("</allfather-context>")
    assert "Confidence: HIGH (87% est. hit@10)" in pack
    assert "Anti-anchoring:" in pack
    assert "1. src/auth.py:1-4 strip_auth_header" in pack
    assert "callers: src/auth.py::handle_redirect" in pack
    assert "callees: src/auth.py::strip_auth_header" in pack
    assert "Related tests: tests/test_auth.py" in pack

    low_pack = format_context_pack(
        {**sample_result, "diagnostics": {"confidence": 0.22, "confidence_band": "low"}},
        top_k=5,
        max_chars=320,
    )
    assert "do NOT anchor" in low_pack
    assert len(low_pack) <= 320
    assert low_pack.endswith("</allfather-context>")


def test_cli_hook_claude_stdin_text_skip_and_error_safety(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    repo = _make_sample_repo(tmp_path / "repo")
    monkeypatch.setenv("ALLFATHER_LOCAL_CACHE_DIR", str(tmp_path / "cache"))

    # 1. Claude Code UserPromptSubmit JSON stdin (uses cwd from JSON!)
    stdin_payload = json.dumps(
        {
            "hook_event_name": "UserPromptSubmit",
            "cwd": str(repo),
            "prompt": "Fix handle_redirect dropping Authorization header in strip_auth_header",
        }
    )
    monkeypatch.setattr(sys, "stdin", io.StringIO(stdin_payload))
    cli.main(["hook", "--assets", str(ASSETS), "--no-daemon", "--format", "claude"])
    claude_out = json.loads(capsys.readouterr().out)
    assert "hookSpecificOutput" in claude_out
    assert claude_out["hookSpecificOutput"]["hookEventName"] == "UserPromptSubmit"
    ctx = claude_out["hookSpecificOutput"]["additionalContext"]
    assert "<allfather-context>" in ctx
    assert "strip_auth_header" in ctx or "handle_redirect" in ctx

    # 2. Trivial prompt skips with zero overhead and returns {}
    monkeypatch.setattr(
        sys, "stdin", io.StringIO(json.dumps({"prompt": "thanks!", "cwd": str(repo)}))
    )
    cli.main(["hook", "--assets", str(ASSETS), "--no-daemon", "--format", "claude"])
    assert json.loads(capsys.readouterr().out) == {}

    # 3. Plain text format with explicit --prompt
    cli.main(
        [
            "hook",
            "--path",
            str(repo),
            "--prompt",
            "Investigate why strip_auth_header removes Authorization on same_host",
            "--assets",
            str(ASSETS),
            "--no-daemon",
            "--format",
            "text",
            "--top-k",
            "3",
            "--max-chars",
            "1200",
        ]
    )
    text_out = capsys.readouterr().out.strip()
    assert text_out.startswith("<allfather-context>")
    assert text_out.endswith("</allfather-context>")
    assert len(text_out) <= 1200

    # 4. Error safety: nonexistent path never crashes, exits 0 with {}
    cli.main(
        [
            "hook",
            "--path",
            str(tmp_path / "does-not-exist"),
            "--prompt",
            "Fix bug in strip_auth_header when redirecting across hosts",
            "--no-daemon",
            "--format",
            "claude",
        ]
    )
    assert json.loads(capsys.readouterr().out) == {}

    # 5. Daemon fast path via try_daemon_call
    def fake_daemon(path, endpoint, payload, timeout=1.0):
        assert endpoint == "/locate"
        return {
            "diagnostics": {"confidence": 0.9, "confidence_band": "high"},
            "hits": [
                {
                    "id": "src/auth.py::strip_auth_header",
                    "path": "src/auth.py",
                    "start_line": 1,
                    "end_line": 4,
                    "qualname": "strip_auth_header",
                    "callers": ["src/auth.py::handle_redirect"],
                    "callees": [],
                }
            ],
        }

    monkeypatch.setattr("allfather.hooks.try_daemon_call", fake_daemon)
    daemon_res = run_preturn_hook(
        prompt="Fix strip_auth_header dropping Authorization header on redirect",
        path=repo,
        output_format="claude",
    )
    assert daemon_res["triggered"] is True
    assert daemon_res["source"] == "daemon"
    assert "strip_auth_header" in daemon_res["context"]


def test_init_hook_idempotently_merges_claude_settings_local(tmp_path: Path, capsys) -> None:
    settings_path = tmp_path / ".claude" / "settings.local.json"
    settings_path.parent.mkdir(parents=True)
    settings_path.write_text(
        json.dumps(
            {
                "permissions": {"allow": ["Bash(git status)"]},
                "hooks": {
                    "PreToolUse": [
                        {"matcher": "Bash", "hooks": [{"type": "command", "command": "echo pre"}]}
                    ],
                    "UserPromptSubmit": [
                        {"hooks": [{"type": "command", "command": "echo existing-user-hook"}]}
                    ],
                },
            },
            indent=2,
        ),
        encoding="utf-8",
    )

    # Dry run must not modify the existing file
    before = settings_path.read_text(encoding="utf-8")
    dry = run_init(tmp_path, targets=["claude"], hook=True, dry_run=True)
    assert dry["hook"]["status"] == "would_update"
    assert settings_path.read_text(encoding="utf-8") == before

    # CLI `allfather init --target claude --hook --json` installs cleanly
    cli.main(["init", "--path", str(tmp_path), "--target", "claude", "--hook", "--json"])
    out1 = json.loads(capsys.readouterr().out)
    assert out1["hook"]["status"] == "updated"

    cfg = json.loads(settings_path.read_text(encoding="utf-8"))
    assert cfg["permissions"] == {"allow": ["Bash(git status)"]}
    assert "PreToolUse" in cfg["hooks"]
    submit = cfg["hooks"]["UserPromptSubmit"]
    assert len(submit) == 2
    assert submit[0]["hooks"][0]["command"] == "echo existing-user-hook"
    assert submit[1]["hooks"][0]["command"] == "uvx allfather hook --format claude"

    # Re-running with a different command-bin updates in place without duplicating
    cli.main(
        [
            "init",
            "--path",
            str(tmp_path),
            "--target",
            "claude",
            "--command-bin",
            "allfather",
            "--hook",
            "--json",
        ]
    )
    capsys.readouterr()
    cfg2 = json.loads(settings_path.read_text(encoding="utf-8"))
    submit2 = cfg2["hooks"]["UserPromptSubmit"]
    assert len(submit2) == 2
    assert submit2[1]["hooks"][0]["command"] == "allfather hook --format claude"


def test_bench_preturn_hook_script_on_jsonl(tmp_path: Path, monkeypatch, capsys) -> None:
    sys.path.insert(0, str(ROOT / "scripts"))
    import bench_preturn_hook as bph

    repo = _make_sample_repo(tmp_path / "repo")
    monkeypatch.setenv("ALLFATHER_LOCAL_CACHE_DIR", str(tmp_path / "cache"))
    jsonl = tmp_path / "issues.jsonl"
    jsonl.write_text(
        "\n".join(
            [
                json.dumps(
                    {
                        "prompt": "Fix handle_redirect dropping Authorization header in strip_auth_header",
                        "gold_files": ["src/auth.py"],
                        "gold_functions": ["src/auth.py::strip_auth_header"],
                    }
                ),
                json.dumps({"prompt": "thanks!", "gold_files": [], "gold_functions": []}),
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    rc = bph.main(
        [
            "--repo",
            str(repo),
            "--jsonl",
            str(jsonl),
            "--assets",
            str(ASSETS),
            "--json",
        ]
    )
    assert rc == 0
    rep = json.loads(capsys.readouterr().out)
    assert rep["total_prompts"] == 2
    assert rep["triggered"] == 1
    assert rep["trigger_rate"] == pytest.approx(0.5)
    assert rep["median_latency_ms"] >= 0.0
    assert rep["p99_latency_ms"] >= rep["p95_latency_ms"] >= rep["median_latency_ms"]
    assert rep["sources"] == {"local": 1, "skipped": 1}
    assert rep["injected_file_hits"] == 1
    assert rep["file_hits_per_1k_tokens"] > 0
    assert rep["mean_injected_tokens"] > 0
    assert rep["hit@5"] == 1.0


def test_hook_total_budget_includes_daemon_and_fallback(tmp_path, monkeypatch):
    import threading
    import time

    release = threading.Event()
    calls = []

    def slow_daemon(*args, timeout):
        calls.append(timeout)
        release.wait(2)

    monkeypatch.setattr("allfather.hooks.try_daemon_call", slow_daemon)
    prompt = "Fix strip_auth_header dropping Authorization header on redirect"
    start = time.monotonic()
    try:
        result = run_preturn_hook(prompt=prompt, path=tmp_path, deadline_ms=60)
        assert time.monotonic() - start < 1
        assert result["source"] == "timeout" and result["output"] == "{}"
        assert len(calls) == 1 and 0 < calls[0] <= 0.06
    finally:
        release.set()


def test_cloudflare_deploy_workflow_structure() -> None:
    wf_path = ROOT / ".github" / "workflows" / "deploy.yml"
    assert wf_path.is_file()
    raw = wf_path.read_bytes()
    assert b"\r\n" not in raw
    text = raw.decode("utf-8")
    assert "workflow_dispatch:" in text
    assert '"web/**"' in text and '"proxy/**"' in text and '"deploy/cloudflare/**"' in text
    assert "CLOUDFLARE_API_TOKEN" in text
    assert "::notice::" in text
    assert "npm ci --ignore-scripts" in text
    assert "VITE_ARCHIVE_PROXY: /relay" in text
    assert "VITE_API: /api" in text
    assert "VITE_GITHUB_PROXY: /gh" in text
    assert "VITE_RERANK_SERVER: /rerank" in text
    assert "cloudflare/wrangler-action@v3" in text
    assert "workingDirectory: deploy/cloudflare" in text
