"""Bounded command capture for Git/Docker clients, never a host-code sandbox."""

from __future__ import annotations

import math
import subprocess
import threading
import time
from pathlib import Path


def capture(
    argv: list[str],
    *,
    seconds: float,
    max_bytes: int = 65536,
    cwd: Path | None = None,
    env: dict[str, str] | None = None,
    binary: bool = False,
    merge_stderr: bool = True,
) -> dict:
    if not math.isfinite(seconds) or seconds <= 0 or max_bytes < 1:
        raise ValueError("command needs positive finite time and output bounds")
    started = time.perf_counter()
    try:
        process = subprocess.Popen(
            argv,
            cwd=cwd,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT if merge_stderr else subprocess.DEVNULL,
        )
    except OSError as error:
        return {
            "status": "launch_error",
            "returncode": None,
            "output": str(error),
            "seconds": time.perf_counter() - started,
            "truncated": False,
        }
    output = bytearray()
    overflow = threading.Event()
    finished = threading.Event()

    def read():
        try:
            assert process.stdout is not None
            while chunk := process.stdout.read1(4096):
                available = max_bytes - len(output)
                output.extend(chunk[:available])
                if len(chunk) > available:
                    overflow.set()
                    break
        finally:
            finished.set()

    reader = threading.Thread(target=read, daemon=True)
    reader.start()
    status = "ok"
    try:
        while process.poll() is None or not finished.is_set():
            if overflow.is_set():
                status = "output_limit"
                break
            if time.perf_counter() - started >= seconds:
                status = "timeout"
                break
            finished.wait(0.01) if not finished.is_set() else time.sleep(0.01)
    finally:
        if process.poll() is None:
            process.kill()
        process.wait()
        reader.join(timeout=1)
        if finished.is_set() and process.stdout is not None:
            process.stdout.close()
    if overflow.is_set():
        status = "output_limit"
    elif status == "ok" and process.returncode:
        status = "nonzero_exit"
    return {
        "status": status,
        "returncode": process.returncode,
        "output": bytes(output) if binary else output.decode("utf-8", errors="replace"),
        "seconds": time.perf_counter() - started,
        "truncated": overflow.is_set() or not finished.is_set(),
    }
