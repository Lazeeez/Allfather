"""Deterministic request/result pairing controls; no NPU or model inference.

Run pinned extracted methods only inside the repository container. Array conversion
is an identity shim, backend work is tagged synthetic data, and schedules are authored.
"""

import __future__

import ast
import copy
import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from queue import Queue
from threading import Condition, local
from types import SimpleNamespace

POOL_PATH = "machine-learning/immich_ml/sessions/rknn/rknnpool.py"
SESSION_PATH = "machine-learning/immich_ml/sessions/rknn/__init__.py"
SCHEDULES = {
    "serial": ["A.put", "A.get", "B.put", "B.get"],
    "fifo": ["A.put", "B.put", "A.get", "B.get"],
    "reversed": ["A.put", "B.put", "B.get", "A.get"],
    "mirrored": ["B.put", "A.put", "A.get", "B.get"],
}


def extract(sources, variant):
    if variant not in {"original", "owned_future"}:
        raise ValueError("unknown variant")
    classes = []
    for path, name, names in (
        (POOL_PATH, "RknnPoolExecutor", ("put", "get")),
        (SESSION_PATH, "RknnSession", ("run",)),
    ):
        tree = ast.parse(sources[path], filename=path)
        matches = [n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == name]
        if len(matches) != 1:
            raise ValueError("source class changed")
        methods = [
            copy.deepcopy(n)
            for n in matches[0].body
            if isinstance(n, ast.FunctionDef) and n.name in names
        ]
        if sorted(n.name for n in methods) != sorted(names):
            raise ValueError("source methods changed")
        classes.append(
            ast.ClassDef(name=name, bases=[], keywords=[], body=methods, decorator_list=[])
        )
    original_hash = hashlib.sha256(
        ast.dump(ast.Module(body=classes, type_ignores=[])).encode()
    ).hexdigest()
    put = next(n for n in classes[0].body if n.name == "put")
    run = classes[1].body[0]
    expected_submit = (
        "self.queue.put(self.pool.submit(self.func, self.rknn_pool[self.num % self.tpes], inputs))"
    )
    if (
        len(put.body) != 2
        or ast.unparse(put.body[0]) != expected_submit
        or ast.unparse(put.body[1]) != "self.num += 1"
    ):
        raise ValueError("pool submission precondition changed")
    submit = [n for n in run.body if ast.unparse(n) == "self.rknnpool.put(input_data)"]
    receive = [n for n in run.body if ast.unparse(n) == "res = self.rknnpool.get()"]
    if len(submit) != 1 or len(receive) != 1:
        raise ValueError("caller pairing precondition changed")
    if variant == "owned_future":
        call = copy.deepcopy(put.body[0].value.args[0])
        put.body[0] = ast.Assign(targets=[ast.Name(id="future", ctx=ast.Store())], value=call)
        put.body.append(ast.Return(value=ast.Name(id="future", ctx=ast.Load())))
        run.body[run.body.index(submit[0])] = ast.parse(
            "future = self.rknnpool.put(input_data)"
        ).body[0]
        run.body[run.body.index(receive[0])] = ast.parse("res = future.result()").body[0]
    module = ast.fix_missing_locations(ast.Module(body=classes, type_ignores=[]))
    namespace = {"np": SimpleNamespace(ascontiguousarray=lambda value: value)}
    # Postpone original type annotations, avoiding numpy imports; method bodies remain intact.
    exec(
        compile(
            module,
            "<extracted-rknn>",
            "exec",
            flags=__future__.annotations.compiler_flag,
            dont_inherit=True,
        ),
        namespace,
    )
    provenance = {
        "source_sha256": {p: hashlib.sha256(raw).hexdigest() for p, raw in sources.items()},
        "original_methods_ast_sha256": original_hash,
        "effective_ast_sha256": hashlib.sha256(ast.dump(module).encode()).hexdigest(),
        "extracted_methods": ["RknnPoolExecutor.get", "RknnPoolExecutor.put", "RknnSession.run"],
        "edited_methods": []
        if variant == "original"
        else ["RknnPoolExecutor.put", "RknnSession.run"],
        "array_conversion": "identity-shim",
        "backend": "tagged-synthetic",
    }
    return namespace["RknnPoolExecutor"], namespace["RknnSession"], provenance


class Schedule:
    def __init__(self, steps):
        self.steps, self.trace = steps, []
        self.condition = Condition()

    def perform(self, step, operation):
        with self.condition:
            ready = self.condition.wait_for(
                lambda: len(self.trace) < len(self.steps) and self.steps[len(self.trace)] == step,
                timeout=2,
            )
            if not ready:
                raise RuntimeError("scheduled operation did not become runnable")
            try:
                return operation()
            finally:
                self.trace.append(step)
                self.condition.notify_all()


def exercise(pool_class, session_class, schedule_name, backend_mode, variant):
    schedule = Schedule(SCHEDULES[schedule_name])
    owner = local()

    def backend(_device, inputs):
        if backend_mode == "error_a" and inputs == ["A"]:
            raise ValueError("backend failure for A")
        return ["result:" + inputs[0]]

    with ThreadPoolExecutor(max_workers=2) as workers:
        pool = pool_class()
        pool.queue, pool.pool, pool.func = Queue(), workers, backend
        pool.rknn_pool, pool.num, pool.tpes = [object(), object()], 0, 2

        class OwnedFuture:
            def __init__(self, future, request):
                self.future, self.request = future, request

            def result(self):
                return schedule.perform(self.request + ".get", self.future.result)

        class Proxy:
            def put(self, inputs):
                owner.request = inputs[0]
                future = schedule.perform(owner.request + ".put", lambda: pool.put(inputs))
                return OwnedFuture(future, owner.request) if variant == "owned_future" else future

            def get(self):
                return schedule.perform(owner.request + ".get", pool.get)

        proxy = Proxy()

        def caller(request):
            session = session_class()
            session.rknnpool = proxy
            try:
                return {"status": "ok", "value": session.run(None, {"input": request})}
            except ValueError as error:
                return {"status": "error", "error": type(error).__name__, "message": str(error)}

        with ThreadPoolExecutor(max_workers=2) as callers:
            futures = {request: callers.submit(caller, request) for request in ("A", "B")}
            outcomes = {request: future.result(timeout=4) for request, future in futures.items()}
    return {
        "schedule": schedule_name,
        "backend_mode": backend_mode,
        "trace": schedule.trace,
        "outcomes": outcomes,
        "remaining_queue": pool.queue.qsize(),
        "submissions": pool.num,
    }


def main():
    sources = {p: (Path("/repo") / p).read_bytes() for p in (POOL_PATH, SESSION_PATH)}
    variants = []
    for variant in ("original", "owned_future"):
        pool, session, provenance = extract(sources, variant)
        cells = [
            exercise(pool, session, schedule, mode, variant)
            for schedule in SCHEDULES
            for mode in ("success", "error_a")
        ]
        variants.append({"variant": variant, "provenance": provenance, "cells": cells})
    print(
        json.dumps(
            {"observation": {"schema": "immich-rknn-pairing-component-v1", "variants": variants}}
        )
    )


if __name__ == "__main__":
    main()
