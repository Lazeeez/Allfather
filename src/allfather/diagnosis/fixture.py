"""Known, locally authored executable faults. No arbitrary repository execution.

The prediction table is hand-authored and complete: this fixture tests the pipeline,
not discovery of hypotheses, learned reasoning, or synthetic-to-real transfer.
"""

from __future__ import annotations

import json
import math
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from allfather.diagnosis.policy import Action, State

FAULTS = ("loader", "adapter", "cache")
PROGRAM = """import json
import sys

old, new, probe = json.loads(sys.argv[1])
raw = new
loaded = LOADER_VALUE
adapted = ADAPTER_VALUE
cached = CACHE_VALUE
displayed = cached if cached is not None else adapted
observations = {
    "reproduce": displayed,
    "raw": raw,
    "loaded": loaded,
    "adapted": adapted,
    "cache": "hit" if cached is not None else "miss",
}
print(json.dumps({"outcome": observations[probe]}))
"""


def program(fault: str | None) -> str:
    if fault is not None and fault not in FAULTS:
        raise ValueError("unknown fixture fault")
    return (
        PROGRAM.replace("LOADER_VALUE", "old" if fault == "loader" else "raw")
        .replace("ADAPTER_VALUE", "old" if fault == "adapter" else "loaded")
        .replace("CACHE_VALUE", "old" if fault == "cache" else "None")
    )


def state(old: str, new: str) -> State:
    if not old or not new or old == new:
        raise ValueError("fixture needs distinct nonempty setting values")
    return State(
        f"Changing the setting from {old} to {new} still displays {old}.",
        {fault: 1 / 3 for fault in FAULTS},
        (
            Action("raw", "Read the raw setting", dict.fromkeys(FAULTS, new), 0.01),
            Action(
                "loaded",
                "Observe the loaded setting",
                {"loader": old, "adapter": new, "cache": new},
                0.03,
            ),
            Action(
                "adapted",
                "Observe the setting after adaptation",
                {"loader": old, "adapter": old, "cache": new},
                0.05,
            ),
            Action(
                "cache",
                "Observe whether the result cache is hit",
                {"loader": "miss", "adapter": "miss", "cache": "hit"},
                0.02,
            ),
        ),
    )


def execute(fault: str | None, old: str, new: str, probe: str, timeout: float) -> dict:
    """Each alternative gets a fresh directory/process. This is NOT a security sandbox."""
    source = program(fault)
    if probe not in {"reproduce", "raw", "loaded", "adapted", "cache"}:
        raise ValueError("unknown fixture probe")
    if not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("timeout must be finite and positive")
    started = time.perf_counter()
    outcome, detail, returncode = None, "", None
    with tempfile.TemporaryDirectory(prefix="allfather-diagnostic-") as directory:
        path = Path(directory) / "fixture.py"
        path.write_text(source, encoding="utf-8")
        try:
            result = subprocess.run(
                [sys.executable, "-I", "-S", str(path), json.dumps([old, new, probe])],
                cwd=directory,
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=timeout,
                check=False,
            )
            returncode = result.returncode
            if returncode:
                status, detail = "error", result.stderr[-2000:]
            else:
                try:
                    outcome = json.loads(result.stdout)["outcome"]
                    if not isinstance(outcome, str):
                        raise ValueError("expected string observation")
                    status = "ok"
                except (ValueError, KeyError, TypeError):
                    status, detail, outcome = "error", "invalid fixture output", None
        except subprocess.TimeoutExpired:
            status, detail = "timeout", "fixture process exceeded its time limit"
        except OSError as error:
            status, detail = "error", f"could not launch fixture: {error}"
    return {
        "action_id": probe,
        "status": status,
        "outcome": outcome,
        "seconds": time.perf_counter() - started,
        "returncode": returncode,
        "detail": detail,
    }
