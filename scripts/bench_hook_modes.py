"""Compare warm, per-prompt and daemon pre-turn hooks against the same local fixes."""

import argparse
import json
import os
import tempfile
import threading
from pathlib import Path

from bench_preturn_hook import _mine_repo_fix_items, evaluate_hook_prompts

from allfather import daemon


def measure(repo: Path, limit: int) -> dict:
    items = _mine_repo_fix_items(repo, limit)
    if not items:
        raise ValueError("No labeled fixes found in repository history")
    results = {}

    def run(name: str, warm: bool, remote: bool) -> None:
        result = evaluate_hook_prompts(repo, items, warm_engine=warm, try_daemon=remote)
        result.pop("repo")
        results[name] = result

    run("warm", True, False)
    run("new-engine", False, False)
    run("no-daemon", False, True)
    repos = {"benchmark": repo}
    hub = daemon.WorkspaceHub(repos)
    try:
        hub.engines["benchmark"].sync()
        with daemon.make_http_server(hub, port=0) as server:
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            try:
                daemon.register_daemon(f"http://127.0.0.1:{server.server_port}", repos)
                run("daemon", False, True)
            finally:
                server.shutdown()
                worker.join()
    finally:
        hub.close()
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path("."))
    parser.add_argument("--limit", type=int, default=25)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="allfather-modes-") as scratch:
        os.environ.pop("ALLFATHER_DAEMON_URL", None)
        os.environ["ALLFATHER_DAEMON_REGISTRY"] = str(Path(scratch) / "daemon.json")
        os.environ["ALLFATHER_LOCAL_CACHE_DIR"] = str(Path(scratch) / "cache")
        print(json.dumps(measure(args.repo.resolve(), args.limit), indent=2))
