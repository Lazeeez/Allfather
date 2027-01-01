"""Persistent multi-repo local HTTP daemon (`allfather serve`).

Keeps one or more local repositories warm in memory (optionally with background watchers)
so CLI/editor integrations and cross-repo searches answer in milliseconds over localhost.
Zero external dependencies (Python stdlib ThreadingHTTPServer bound strictly to 127.0.0.1).
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from allfather.local import LocalEngine, default_assets_dir
from allfather.search.epzero_index import default_ann_mode

_ALLOWED_CORS_ORIGIN_RE = re.compile(
    r"^(?:https://(?:www\.)?allfather\.dev|http://(?:localhost|127\.0\.0\.1)(?::\d{1,5})?)$",
    re.I,
)


def _cors_origin(origin: str | None) -> str | None:
    if origin and _ALLOWED_CORS_ORIGIN_RE.match(origin.strip()):
        return origin.strip()
    return None


class WorkspaceHub:
    """Thread-safe registry of one or more warm LocalEngine instances."""

    def __init__(
        self,
        repos: dict[str, Path],
        *,
        assets_dir: Path | None = None,
        use_semantic: bool = True,
        rerank_adapter: Path | None = None,
        watch: bool = False,
        ann: str | None = None,
    ) -> None:
        if not repos:
            raise ValueError("WorkspaceHub requires at least one repository")
        resolved_assets = (assets_dir or default_assets_dir()).resolve()
        self.started_at = time.monotonic()
        self.engines: dict[str, LocalEngine] = {}
        self._lock = threading.RLock()
        for name, path in repos.items():
            eng = LocalEngine(
                root=path,
                assets_dir=resolved_assets,
                use_semantic=use_semantic,
                rerank_adapter=rerank_adapter,
                ann=ann or default_ann_mode(),
            )
            if watch:
                eng.start_watcher()
            self.engines[name] = eng

    def close(self) -> None:
        with self._lock:
            for eng in self.engines.values():
                eng.close()

    def _select(self, repo: str | None) -> list[tuple[str, LocalEngine]]:
        if repo:
            if repo not in self.engines:
                raise KeyError(
                    f"Unknown repository '{repo}'. Mounted: {', '.join(sorted(self.engines))}"
                )
            return [(repo, self.engines[repo])]
        return list(self.engines.items())

    def status(self) -> dict[str, Any]:
        return {
            "status": "ok",
            "uptime_s": round(time.monotonic() - self.started_at, 1),
            "repos": {name: eng.status() for name, eng in self.engines.items()},
        }

    def locate(self, payload: dict[str, Any]) -> dict[str, Any]:
        query = str(payload.get("query", "")).strip()
        if not query:
            raise ValueError("query is required")
        top_k = max(1, min(int(payload.get("top_k", 10)), 50))
        include_tests = bool(payload.get("include_tests", False))
        include_text = bool(payload.get("include_text", False))
        listwise = bool(payload.get("listwise", False))
        scope = payload.get("scope") or None
        selected = self._select(payload.get("repo") or None)
        if len(selected) == 1:
            name, eng = selected[0]
            res = eng.locate(
                query,
                top_k_results=top_k,
                include_tests=include_tests,
                scope=scope,
                include_text=include_text,
                listwise=listwise,
            )
            return {"repo": name, **res.to_dict(include_text=include_text)}

        merged_hits: list[dict[str, Any]] = []
        per_repo: dict[str, Any] = {}
        for name, eng in selected:
            res = eng.locate(
                query,
                top_k_results=top_k,
                include_tests=include_tests,
                scope=scope,
                include_text=include_text,
                listwise=listwise,
            )
            per_repo[name] = res.diagnostics.to_dict()
            for h in res.hits:
                merged_hits.append({"repo": name, **h.to_dict(include_text=include_text)})
        merged_hits.sort(key=lambda item: -float(item.get("score", 0.0)))
        return {
            "federated": True,
            "repos": list(per_repo),
            "diagnostics_by_repo": per_repo,
            "hits": merged_hits[:top_k],
        }

    def query_code(self, payload: dict[str, Any]) -> dict[str, Any]:
        query = str(payload.get("query", "")).strip()
        if not query:
            raise ValueError("query is required")
        top_k = max(1, min(int(payload.get("top_k", 20)), 50))
        regex = bool(payload.get("regex", False))
        case_sensitive = bool(payload.get("case_sensitive", False))
        scope = payload.get("scope") or None
        selected = self._select(payload.get("repo") or None)
        if len(selected) == 1:
            name, eng = selected[0]
            out = eng.search_code(
                query,
                top_k_results=top_k,
                scope=scope,
                regex=regex,
                case_sensitive=case_sensitive,
            )
            return {"repo": name, **out}

        merged: list[dict[str, Any]] = []
        total = 0
        for name, eng in selected:
            out = eng.search_code(
                query,
                top_k_results=top_k,
                scope=scope,
                regex=regex,
                case_sensitive=case_sensitive,
            )
            total += int(out.get("total_matched", 0))
            for h in out.get("hits", []):
                merged.append({"repo": name, **h})
        merged.sort(key=lambda item: -float(item.get("score", 0.0)))
        return {"federated": True, "total_matched": total, "hits": merged[:top_k]}

    def context_pack(self, payload: dict[str, Any]) -> dict[str, Any]:
        query = str(payload.get("query", "")).strip()
        if not query:
            raise ValueError("query is required")
        selected = self._select(payload.get("repo") or None)
        name, eng = selected[0]
        pack = eng.build_context_pack(
            query,
            max_tokens=max(400, min(int(payload.get("max_tokens", 4000)), 24_000)),
            include_tests=bool(payload.get("include_tests", False)),
            scope=payload.get("scope") or None,
            listwise=bool(payload.get("listwise", False)),
        )
        return {"repo": name, **pack}

    def refs(self, payload: dict[str, Any]) -> dict[str, Any]:
        symbol = str(payload.get("symbol", "")).strip()
        if not symbol:
            raise ValueError("symbol is required")
        limit = max(1, min(int(payload.get("limit", 50)), 100))
        include_tests = bool(payload.get("include_tests", True))
        selected = self._select(payload.get("repo") or None)
        if len(selected) == 1:
            name, eng = selected[0]
            return {
                "repo": name,
                **eng.find_references(symbol, include_tests=include_tests, limit=limit),
            }
        merged: list[dict[str, Any]] = []
        total = 0
        for name, eng in selected:
            res = eng.find_references(symbol, include_tests=include_tests, limit=limit)
            total += int(res.get("total", 0))
            for r in res.get("references", []):
                merged.append({"repo": name, **r})
        return {"federated": True, "symbol": symbol, "total": total, "references": merged[:limit]}

    def impact(self, payload: dict[str, Any]) -> dict[str, Any]:
        selected = self._select(payload.get("repo") or None)
        name, eng = selected[0]
        return {
            "repo": name,
            **eng.diff_impact(
                ref=payload.get("ref") or None,
                depth=max(1, min(int(payload.get("depth", 2)), 3)),
                limit=max(1, min(int(payload.get("limit", 15)), 30)),
            ),
        }


def make_http_server(
    hub: WorkspaceHub, *, host: str = "127.0.0.1", port: int = 7777
) -> ThreadingHTTPServer:
    """Create a localhost ThreadingHTTPServer backed by `hub`."""

    class _Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return

        def _send_cors_headers(self) -> None:
            origin = _cors_origin(self.headers.get("Origin"))
            if origin:
                self.send_header("Access-Control-Allow-Origin", origin)
                self.send_header("Vary", "Origin")
                self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
                self.send_header("Access-Control-Allow-Headers", "Content-Type")
                self.send_header("Access-Control-Allow-Private-Network", "true")

        def _send_json(self, code: int, body: dict[str, Any]) -> None:
            raw = json.dumps(body).encode("utf-8")
            self.send_response(code)
            self._send_cors_headers()
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            try:
                self.end_headers()
                self.wfile.write(raw)
            except ConnectionError:
                # A hook can exhaust its deadline before a slow lookup finishes.
                # A second HTTP response cannot reach a disconnected client.
                self.close_connection = True

        def do_OPTIONS(self) -> None:  # noqa: N802
            self.send_response(204)
            self._send_cors_headers()
            self.send_header("Content-Length", "0")
            self.end_headers()

        def do_GET(self) -> None:  # noqa: N802
            path = self.path.split("?", 1)[0].rstrip("/") or "/"
            if path in ("/", "/health"):
                self._send_json(
                    200,
                    {
                        "status": "ok",
                        "repos": sorted(hub.engines),
                        "uptime_s": round(time.monotonic() - hub.started_at, 1),
                    },
                )
            elif path == "/repos":
                self._send_json(200, hub.status())
            else:
                self._send_json(404, {"error": f"Unknown endpoint: {path}"})

        def do_POST(self) -> None:  # noqa: N802
            path = self.path.split("?", 1)[0].rstrip("/")
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if length < 0:
                    self._send_json(400, {"error": "Invalid Content-Length"})
                    return
                if length > 2_000_000:
                    self._send_json(413, {"error": "Payload too large"})
                    return
                raw = self.rfile.read(length) if length > 0 else b"{}"
                payload = json.loads(raw.decode("utf-8")) if raw.strip() else {}
                if not isinstance(payload, dict):
                    raise ValueError("JSON body must be an object")
                if path == "/locate":
                    self._send_json(200, hub.locate(payload))
                elif path == "/query":
                    self._send_json(200, hub.query_code(payload))
                elif path == "/context-pack":
                    self._send_json(200, hub.context_pack(payload))
                elif path == "/refs":
                    self._send_json(200, hub.refs(payload))
                elif path == "/impact":
                    self._send_json(200, hub.impact(payload))
                else:
                    self._send_json(404, {"error": f"Unknown endpoint: {path}"})
            except KeyError as err:
                self._send_json(404, {"error": str(err)})
            except (ValueError, json.JSONDecodeError) as err:
                self._send_json(400, {"error": str(err)})
            except Exception as err:
                self._send_json(500, {"error": str(err)})

    return ThreadingHTTPServer((host, port), _Handler)


def parse_repo_specs(specs: list[str]) -> dict[str, Path]:
    """Parse `name=path` or `path` CLI repo specs into a unique mapping."""
    repos: dict[str, Path] = {}
    for spec in specs:
        if "=" in spec and not Path(spec).exists():
            name, raw_path = spec.split("=", 1)
            path = Path(raw_path).resolve()
            key = name.strip() or path.name
        else:
            path = Path(spec).resolve()
            key = path.name or "workspace"
        base = key
        idx = 2
        while key in repos:
            key = f"{base}-{idx}"
            idx += 1
        repos[key] = path
    return repos


def daemon_registry_path() -> Path:
    env = os.environ.get("ALLFATHER_DAEMON_REGISTRY")
    if env:
        return Path(env)
    return Path.home() / ".cache" / "allfather" / "daemon.json"


def register_daemon(url: str, repos: dict[str, Path]) -> Path:
    """Persist active localhost daemon metadata so CLI commands reuse the warm server."""
    reg = daemon_registry_path()
    reg.parent.mkdir(parents=True, exist_ok=True)
    data = {
        "url": url.rstrip("/"),
        "pid": os.getpid(),
        "started_at": time.time(),
        "repos": {name: str(p.resolve()) for name, p in repos.items()},
    }
    reg.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return reg


def unregister_daemon(url: str | None = None) -> None:
    reg = daemon_registry_path()
    if not reg.is_file():
        return
    try:
        if url is not None:
            data = json.loads(reg.read_text(encoding="utf-8"))
            if data.get("url") != url.rstrip("/"):
                return
        reg.unlink(missing_ok=True)
    except OSError:
        pass


def discover_daemon(root: Path | None = None) -> tuple[str, str | None] | None:
    """Return `(base_url, mounted_repo_name)` if a live daemon serves `root` (or any repo)."""
    env_url = os.environ.get("ALLFATHER_DAEMON_URL", "").strip().rstrip("/")
    if env_url:
        return env_url, None
    reg = daemon_registry_path()
    if not reg.is_file():
        return None
    try:
        data = json.loads(reg.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    url = str(data.get("url") or "").rstrip("/")
    repos: dict[str, str] = data.get("repos") or {}
    if not url:
        return None
    if root is None:
        return url, None
    resolved = str(root.resolve())
    for name, mounted in repos.items():
        if str(Path(mounted).resolve()) == resolved:
            return url, name
    return None


def try_daemon_call(
    root: Path,
    endpoint: str,
    payload: dict[str, Any],
    *,
    timeout: float = 2.5,
) -> dict[str, Any] | None:
    """Forward a CLI request to a warm localhost daemon if one mounts `root`; else return None."""
    found = discover_daemon(root)
    if found is None:
        return None
    url, repo_name = found
    body = dict(payload)
    if repo_name and "repo" not in body:
        body["repo"] = repo_name
    req = urllib.request.Request(
        f"{url}{endpoint}",
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if resp.status != 200:
                return None
            return json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError):
        return None
