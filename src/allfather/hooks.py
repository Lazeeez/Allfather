"""Track A pre-turn agent context hook (`allfather hook`).

Provides a fast, safe `UserPromptSubmit` context injector for coding agents (e.g. Claude Code).
Skips trivial chat turns with zero indexing overhead, queries a warm localhost daemon (or falls
back to incremental `LocalEngine`), and emits a compact, confidence-calibrated `<allfather-context>`
block with anti-anchoring guidance. Never crashes the host agent on error.
"""

from __future__ import annotations

import json
import re
import threading
import time
from pathlib import Path
from typing import Any

from allfather.daemon import try_daemon_call
from allfather.local import LocalEngine, default_assets_dir

_TRIVIAL_PROMPT_RE = re.compile(
    r"^(?:"
    r"hi|hello|hey|yo|sup|greetings|good\s+(?:morning|afternoon|evening)"
    r"|thanks|thank\s+you|thx|ty|cheers|appreciated"
    r"|ok|okay|k|kk|yes|yeah|yep|yup|no|nope|nah|sure|sounds\s+good"
    r"|looks\s+good|lgtm|nice|great|awesome|cool|perfect|got\s+it|understood"
    r"|continue|please\s+continue|go\s+ahead|carry\s+on|proceed|next|done|stop|cancel|abort"
    r"|commit|push|ship\s+it|bye|goodbye"
    r")(?:\s+(?:please|thanks|thank\s+you|claude|agent|assistant|now))?[.!?,]*$",
    re.IGNORECASE,
)

_CODE_PUNCT_CHARS = frozenset("_./:(-")


def should_trigger_hook(prompt: str, min_chars: int = 24) -> bool:
    """Return True if `prompt` looks substantive enough to warrant pre-turn code localization.

    Skips empty text, slash commands (`/help`, `/compact`, etc.), trivial conversational
    greetings/acknowledgements, short prompts (< `min_chars`), and bare single-word commands.
    """
    if not prompt:
        return False
    cleaned = " ".join(prompt.strip().split())
    if not cleaned:
        return False
    if cleaned.startswith("/"):
        return False
    if _TRIVIAL_PROMPT_RE.match(cleaned):
        return False
    if len(cleaned) < max(1, int(min_chars)):
        return False
    words = cleaned.split()
    return not (len(words) < 2 and not any(ch in cleaned for ch in _CODE_PUNCT_CHARS))


def _anti_anchoring_note(band: str, calibrated: bool) -> str:
    b = (band or "low").lower()
    if b == "high" and calibrated:
        return (
            "Anti-anchoring: Start by inspecting these top candidates, but verify callers/tests "
            "and do not assume the root cause is restricted to rank #1."
        )
    if b == "medium" or (b == "high" and not calibrated):
        return (
            "Anti-anchoring: Treat these candidates as starting leads only; verify hypotheses "
            "with targeted reads or searches before editing."
        )
    return (
        "Anti-anchoring: Low localization confidence — do NOT anchor on these leads; "
        "broaden your search across the repository and verify directly."
    )


def format_context_pack(
    result: dict[str, Any],
    top_k: int = 5,
    max_chars: int = 2800,
) -> str:
    """Render a compact, calibrated `<allfather-context>` block bounded by `max_chars`."""
    hits = list(result.get("hits") or ())[: max(1, int(top_k))]
    if not hits:
        return ""

    diag = result.get("diagnostics") or {}
    band = str(diag.get("confidence_band") or "low").lower()
    conf = diag.get("confidence")
    calibrated = bool(diag.get("confidence_calibrated", True))
    if isinstance(conf, (int, float)):
        conf_label = f"{band.upper()} ({round(float(conf) * 100)}% est. hit@10)"
        if not calibrated:
            conf_label += " [uncalibrated]"
    else:
        conf_label = band.upper()

    open_tag = "<allfather-context>"
    close_tag = "</allfather-context>"
    header_lines = [
        open_tag,
        f"Confidence: {conf_label}",
        _anti_anchoring_note(band, calibrated),
        "Top candidate functions:",
    ]

    budget = max(len(open_tag) + len(close_tag) + 64, int(max_chars))
    body_lines: list[str] = list(header_lines)
    used = sum(len(ln) + 1 for ln in body_lines) + len(close_tag) + 1

    for idx, hit in enumerate(hits, start=1):
        path = str(hit.get("path") or "")
        start = int(hit.get("start_line") or 1)
        end = int(hit.get("end_line") or start)
        qual = str(hit.get("qualname") or hit.get("id") or "")
        reasons = [str(r) for r in (hit.get("reasons") or ())[:2]]
        reason_suffix = f"  [{', '.join(reasons)}]" if reasons else ""
        entry_lines = [f"{idx}. {path}:{start}-{end} {qual}{reason_suffix}"]

        callers = [str(c) for c in (hit.get("callers") or ())[:3]]
        callees = [str(c) for c in (hit.get("callees") or ())[:3]]
        if callers or callees:
            rel_parts: list[str] = []
            if callers:
                rel_parts.append("callers: " + ", ".join(callers))
            if callees:
                rel_parts.append("callees: " + ", ".join(callees))
            entry_lines.append("   " + " | ".join(rel_parts))

        entry_cost = sum(len(ln) + 1 for ln in entry_lines)
        if used + entry_cost > budget:
            if idx == 1:
                # Always keep at least the first hit line truncated to budget.
                avail = max(24, budget - used - 4)
                body_lines.append(entry_lines[0][:avail].rstrip() + "...")
                used += len(body_lines[-1]) + 1
            break
        body_lines.extend(entry_lines)
        used += entry_cost

    related_tests = list(result.get("related_tests") or ())[:4]
    if related_tests:
        test_paths = [str(t.get("path") or "") for t in related_tests if t.get("path")]
        if test_paths:
            test_line = "Related tests: " + ", ".join(test_paths)
            if used + len(test_line) + 1 <= budget:
                body_lines.append(test_line)
                used += len(test_line) + 1

    body_lines.append(close_tag)
    rendered = "\n".join(body_lines)
    if len(rendered) > int(max_chars) and int(max_chars) > len(close_tag) + 8:
        keep = int(max_chars) - len(close_tag) - 5
        rendered = rendered[:keep].rstrip() + "\n...\n" + close_tag
    return rendered


def parse_hook_input(
    *,
    prompt: str | None = None,
    stdin_text: str | None = None,
    path: Path | None = None,
) -> tuple[str, Path]:
    """Parse either Claude Code `UserPromptSubmit` JSON stdin or raw prompt text."""
    resolved_prompt = (prompt or "").strip()
    resolved_path: Path | None = path

    raw = (stdin_text or "").strip()
    if raw:
        parsed_json: Any = None
        if raw.startswith("{"):
            try:
                parsed_json = json.loads(raw)
            except json.JSONDecodeError:
                parsed_json = None
        if isinstance(parsed_json, dict):
            if not resolved_prompt:
                resolved_prompt = str(parsed_json.get("prompt") or "").strip()
            if resolved_path is None:
                cwd = parsed_json.get("cwd")
                if isinstance(cwd, str) and cwd.strip():
                    resolved_path = Path(cwd.strip())
        elif not resolved_prompt:
            resolved_prompt = raw

    return resolved_prompt, (resolved_path if resolved_path is not None else Path("."))


def _render_output(
    output_format: str, hook_output: dict[str, Any], context: str, meta: dict[str, Any]
) -> str:
    fmt = (output_format or "claude").lower()
    if fmt == "text":
        return context
    if fmt == "json":
        return json.dumps(meta, indent=2)
    return json.dumps(hook_output)


# Local indexing can block in native code. Bound both the caller's wait and the
# number of unfinished lookups retained by a long-running client.
_hook_slots = threading.BoundedSemaphore(2)


def run_preturn_hook(
    *,
    prompt: str | None = None,
    stdin_text: str | None = None,
    path: Path | None = None,
    top_k: int = 5,
    max_chars: int = 2800,
    min_chars: int = 24,
    output_format: str = "claude",
    assets_dir: Path | None = None,
    use_semantic: bool = True,
    daemon_timeout: float = 1.0,
    no_daemon: bool = False,
    deadline_ms: float = 1500,
    engine: LocalEngine | None = None,
) -> dict[str, Any]:
    """Return empty context when the total daemon plus fallback budget expires."""
    start = time.perf_counter()
    deadline = start + max(0.0, deadline_ms) / 1000
    result: list[dict[str, Any]] = []
    done = threading.Event()

    def lookup() -> None:
        try:
            result.append(
                _lookup_hook(
                    prompt=prompt,
                    stdin_text=stdin_text,
                    path=path,
                    top_k=top_k,
                    max_chars=max_chars,
                    min_chars=min_chars,
                    output_format=output_format,
                    assets_dir=assets_dir,
                    use_semantic=use_semantic,
                    daemon_timeout=daemon_timeout,
                    no_daemon=no_daemon,
                    engine=engine,
                    deadline=deadline,
                )
            )
        finally:
            _hook_slots.release()
            done.set()

    if deadline > start and _hook_slots.acquire(blocking=False):
        try:
            threading.Thread(target=lookup, daemon=True, name="allfather-hook").start()
        except RuntimeError:
            _hook_slots.release()
        else:
            if (
                done.wait(max(0.0, deadline - time.perf_counter()))
                and result
                and time.perf_counter() <= deadline
            ):
                return result[0]

    payload: dict[str, Any] = {
        "triggered": False,
        "context": "",
        "hook_output": {},
        "result": None,
        "latency_ms": round((time.perf_counter() - start) * 1000.0, 2),
        "source": "timeout",
    }
    payload["output"] = _render_output(output_format, {}, "", payload)
    return payload


def _lookup_hook(
    *,
    deadline: float,
    prompt: str | None = None,
    stdin_text: str | None = None,
    path: Path | None = None,
    top_k: int = 5,
    max_chars: int = 2800,
    min_chars: int = 24,
    output_format: str = "claude",
    assets_dir: Path | None = None,
    use_semantic: bool = True,
    daemon_timeout: float = 1.0,
    no_daemon: bool = False,
    engine: LocalEngine | None = None,
) -> dict[str, Any]:
    """Run the pre-turn context hook safely; never raises on indexing or I/O errors.

    Returns a dictionary containing:
      - `triggered`: bool
      - `context`: rendered `<allfather-context>` string (empty when skipped or on error)
      - `hook_output`: Claude Code `UserPromptSubmit` dict (`{"hookSpecificOutput": ...}` or `{}`)
      - `output`: formatted string for stdout according to `output_format` (`claude`|`text`|`json`)
      - `result`: underlying locate result dict (or None)
      - `latency_ms`: elapsed milliseconds
      - `source`: `"daemon"` | `"local"` | `"skipped"` | `"error"`
    """
    t0 = time.perf_counter()
    try:
        query, repo_path = parse_hook_input(prompt=prompt, stdin_text=stdin_text, path=path)
        if not should_trigger_hook(query, min_chars=min_chars):
            latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            payload: dict[str, Any] = {
                "triggered": False,
                "context": "",
                "hook_output": {},
                "result": None,
                "latency_ms": latency_ms,
                "source": "skipped",
            }
            payload["output"] = _render_output(output_format, {}, "", payload)
            return payload

        result_dict: dict[str, Any] | None = None
        source = "local"

        if engine is not None:
            loc = engine.locate(query, top_k_results=max(1, int(top_k)))
            result_dict = loc.to_dict(include_text=False)
            source = "local"
        else:
            if not no_daemon and assets_dir is None and use_semantic:
                remote = try_daemon_call(
                    repo_path,
                    "/locate",
                    {
                        "query": query,
                        "top_k": max(1, int(top_k)),
                        "include_tests": False,
                        "include_text": False,
                    },
                    timeout=min(daemon_timeout, max(0.001, deadline - time.perf_counter())),
                )
                if isinstance(remote, dict) and "hits" in remote:
                    result_dict = remote
                    source = "daemon"

            if result_dict is None:
                if time.perf_counter() >= deadline:
                    raise TimeoutError("pre-turn deadline exceeded")
                if not repo_path.exists():
                    raise FileNotFoundError(f"Repository path does not exist: {repo_path}")
                with LocalEngine(
                    root=repo_path,
                    assets_dir=assets_dir or default_assets_dir(),
                    use_semantic=use_semantic,
                ) as local_eng:
                    loc = local_eng.locate(query, top_k_results=max(1, int(top_k)))
                    result_dict = loc.to_dict(include_text=False)
                    source = "local"

        context = format_context_pack(result_dict, top_k=top_k, max_chars=max_chars)
        hook_output: dict[str, Any] = (
            {
                "hookSpecificOutput": {
                    "hookEventName": "UserPromptSubmit",
                    "additionalContext": context,
                }
            }
            if context
            else {}
        )
        latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        payload = {
            "triggered": bool(context),
            "context": context,
            "hook_output": hook_output,
            "result": result_dict,
            "latency_ms": latency_ms,
            "source": source if context else "skipped",
        }
        payload["output"] = _render_output(output_format, hook_output, context, payload)
        return payload
    except Exception as err:
        latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        payload = {
            "triggered": False,
            "context": "",
            "hook_output": {},
            "result": None,
            "latency_ms": latency_ms,
            "source": "error",
            "error": str(err),
        }
        payload["output"] = _render_output(output_format, {}, "", payload)
        return payload
