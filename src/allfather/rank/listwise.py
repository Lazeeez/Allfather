"""Opt-in Stage-4 Listwise & Call-Graph Cluster Reranker (BYOK: OpenAI, Anthropic, Gemini, Ollama).

Scores the top-10 candidate cluster jointly in one compact LLM call using only Python's
standard library (`urllib.request`), returning:
  - A joint root-cause ordering over candidate indices,
  - An adaptive shortlist size (`recommended_count`), and
  - Concise root-cause hypotheses per top candidate.

Never runs unless explicitly opted in (`--listwise` / `listwise=True`), and degrades
gracefully to the prior stage ordering if credentials are missing or the API call fails.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any

_DEFAULT_MODELS = {
    "openai": "gpt-4o-mini",
    "anthropic": "claude-3-5-haiku-latest",
    "gemini": "gemini-2.0-flash",
    "ollama": "qwen2.5-coder:7b",
}


@dataclass(frozen=True, slots=True)
class ListwiseConfig:
    provider: str
    model: str
    api_key: str | None = None
    base_url: str | None = None
    timeout: float = 25.0


@dataclass(frozen=True, slots=True)
class ListwiseResult:
    ordered_ids: tuple[str, ...]
    recommended_count: int
    hypotheses: tuple[dict[str, str], ...]
    provider: str
    model: str


def detect_listwise_config() -> ListwiseConfig | None:
    """Resolve BYOK provider/model/key from environment variables."""
    provider = os.environ.get("ALLFATHER_LLM_PROVIDER", "").strip().lower()
    model = os.environ.get("ALLFATHER_LLM_MODEL", "").strip()
    explicit_key = os.environ.get("ALLFATHER_LLM_API_KEY", "").strip() or None
    ollama_url = os.environ.get("ALLFATHER_OLLAMA_URL", "").strip()

    if not provider:
        if os.environ.get("OPENAI_API_KEY"):
            provider = "openai"
        elif os.environ.get("ANTHROPIC_API_KEY"):
            provider = "anthropic"
        elif os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY"):
            provider = "gemini"
        elif ollama_url:
            provider = "ollama"
        else:
            return None

    if provider not in _DEFAULT_MODELS:
        return None
    key_map = {
        "openai": explicit_key or os.environ.get("OPENAI_API_KEY"),
        "anthropic": explicit_key or os.environ.get("ANTHROPIC_API_KEY"),
        "gemini": explicit_key
        or os.environ.get("GEMINI_API_KEY")
        or os.environ.get("GOOGLE_API_KEY"),
        "ollama": None,
    }
    api_key = key_map[provider]
    if provider != "ollama" and not api_key:
        return None
    base_url = (
        os.environ.get("ALLFATHER_LLM_BASE_URL", "").strip()
        or (ollama_url if provider == "ollama" else "")
        or None
    )
    return ListwiseConfig(
        provider=provider,
        model=model or _DEFAULT_MODELS[provider],
        api_key=api_key,
        base_url=base_url,
    )


def build_listwise_prompt(query: str, candidates: list[dict[str, Any]]) -> str:
    """Compact prompt presenting top candidates + their 1-hop call graph for joint reasoning."""
    blocks: list[str] = []
    for idx, c in enumerate(candidates, start=1):
        snippet = str(c.get("text") or "")[:900]
        callers = ", ".join(c.get("callers", [])[:4]) or "none"
        callees = ", ".join(c.get("callees", [])[:4]) or "none"
        blocks.append(
            f"[{idx}] id={c['id']} ({c['path']}:{c['start_line']}-{c['end_line']})\n"
            f"callers: {callers} | callees: {callees}\n"
            f"```\n{snippet}\n```"
        )
    return (
        "You are a precision bug localization ranker. Given a bug report and candidate functions "
        "with their call-graph neighbors, rank the candidates most likely to require code edits.\n"
        "Respond with ONLY valid JSON in this exact schema:\n"
        '{"order":[1,2,...],"recommended_count":2,"hypotheses":[{"index":1,"reason":"concise 1-sentence cause"}]}\n\n'
        f"## Bug Report\n{query[:2000]}\n\n"
        "## Candidates\n" + "\n\n".join(blocks)
    )


def _extract_json_object(raw: str) -> dict[str, Any] | None:
    text = raw.strip()
    decoder = json.JSONDecoder()
    pos = text.find("{")
    while pos != -1:
        try:
            parsed, _ = decoder.raw_decode(text, pos)
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            pass
        pos = text.find("{", pos + 1)
    return None


def _call_provider(cfg: ListwiseConfig, prompt: str) -> str:
    if cfg.provider == "openai":
        url = (cfg.base_url or "https://api.openai.com/v1").rstrip("/") + "/chat/completions"
        body = {
            "model": cfg.model,
            "temperature": 0,
            "response_format": {"type": "json_object"},
            "messages": [{"role": "user", "content": prompt}],
        }
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {cfg.api_key}",
        }
        req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), headers=headers)
        with urllib.request.urlopen(req, timeout=cfg.timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        return str(data["choices"][0]["message"]["content"])

    if cfg.provider == "anthropic":
        url = (cfg.base_url or "https://api.anthropic.com").rstrip("/") + "/v1/messages"
        body = {
            "model": cfg.model,
            "max_tokens": 600,
            "temperature": 0,
            "messages": [{"role": "user", "content": prompt}],
        }
        headers = {
            "Content-Type": "application/json",
            "x-api-key": str(cfg.api_key),
            "anthropic-version": "2023-06-01",
        }
        req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), headers=headers)
        with urllib.request.urlopen(req, timeout=cfg.timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        return "".join(
            part.get("text", "") for part in data.get("content", []) if isinstance(part, dict)
        )

    if cfg.provider == "gemini":
        base = (cfg.base_url or "https://generativelanguage.googleapis.com/v1beta").rstrip("/")
        url = f"{base}/models/{cfg.model}:generateContent"
        body = {
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"temperature": 0, "responseMimeType": "application/json"},
        }
        req = urllib.request.Request(
            url,
            data=json.dumps(body).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "x-goog-api-key": str(cfg.api_key),
            },
        )
        with urllib.request.urlopen(req, timeout=cfg.timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        parts = data["candidates"][0]["content"]["parts"]
        return "".join(str(p.get("text", "")) for p in parts if isinstance(p, dict))

    # ollama local endpoint
    base = (cfg.base_url or "http://127.0.0.1:11434").rstrip("/")
    url = f"{base}/api/generate"
    body = {"model": cfg.model, "prompt": prompt, "stream": False, "format": "json"}
    req = urllib.request.Request(
        url,
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=cfg.timeout) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    return str(data.get("response", ""))


def rerank_listwise(
    query: str,
    candidates: list[dict[str, Any]],
    *,
    config: ListwiseConfig | None = None,
    transport: Any = None,
) -> ListwiseResult | None:
    """Jointly rerank up to 10 candidates with an opt-in BYOK/local LLM provider."""
    cfg = config or detect_listwise_config()
    if cfg is None or len(candidates) < 2:
        return None
    head = candidates[:10]
    prompt = build_listwise_prompt(query, head)
    try:
        raw = transport(cfg, prompt) if transport is not None else _call_provider(cfg, prompt)
    except (
        OSError,
        urllib.error.URLError,
        KeyError,
        ValueError,
        TimeoutError,
        IndexError,
        TypeError,
    ):
        return None
    if not isinstance(raw, str):
        return None
    parsed = _extract_json_object(raw)
    if parsed is None:
        return None

    n = len(head)
    raw_order = parsed.get("order")
    seen: list[int] = []
    if isinstance(raw_order, list):
        for item in raw_order:
            if type(item) is int and 1 <= item <= n and (item - 1) not in seen:
                seen.append(item - 1)
    for idx in range(n):
        if idx not in seen:
            seen.append(idx)
    ordered_ids = tuple(head[i]["id"] for i in seen)

    rec_raw = parsed.get("recommended_count", min(3, n))
    rec = rec_raw if type(rec_raw) is int else min(3, n)
    rec = max(1, min(rec, n))

    hyps: list[dict[str, str]] = []
    raw_hyps = parsed.get("hypotheses")
    if isinstance(raw_hyps, list):
        for item in raw_hyps[:5]:
            if not isinstance(item, dict):
                continue
            idx_val = item.get("index")
            reason = str(item.get("reason", "")).strip()
            if type(idx_val) is int and 1 <= idx_val <= n and reason:
                hyps.append({"id": head[idx_val - 1]["id"], "reason": reason[:240]})

    return ListwiseResult(
        ordered_ids=ordered_ids,
        recommended_count=rec,
        hypotheses=tuple(hyps),
        provider=cfg.provider,
        model=cfg.model,
    )
