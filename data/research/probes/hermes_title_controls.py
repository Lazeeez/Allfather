"""Observe extracted auxiliary routing with local provider-resolution doubles only.

No provider catalog, credential lookup, network client, generation or UI is run.
The candidate removes title_generation from the fast-task set, preserving the route.
"""

import ast
import copy
import hashlib
import json
from itertools import product
from pathlib import Path
from types import SimpleNamespace

SOURCE = "agent/auxiliary_client.py"
PROVIDERS = ("opencode-zen", "opencode-go")
TASKS = ("title_generation", "compression")
FAST = {"absent": "", "same": "main-model", "different": "fast-model"}


def ast_hash(node):
    return hashlib.sha256(ast.dump(node, include_attributes=False).encode()).hexdigest()


def extract(source, variant):
    if variant not in {"original", "main_model_titles"}:
        raise ValueError("unknown title variant")
    tree = ast.parse(source)
    functions = [
        n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "_resolve_auto_route"
    ]
    assignments = [
        n
        for n in tree.body
        if isinstance(n, ast.AnnAssign)
        and isinstance(n.target, ast.Name)
        and n.target.id == "_FAST_MODEL_TASKS"
    ]
    if len(functions) != 1 or len(assignments) != 1 or functions[0].decorator_list:
        raise ValueError("unexpected route or fast-task declaration")
    declaration, function = assignments[0], functions[0]
    expected = ast.parse('frozenset({"title_generation"})', mode="eval").body
    if ast_hash(declaration.value) != ast_hash(expected):
        raise ValueError("fast-task membership precondition changed")
    original = ast_hash(declaration.value)
    changed = int(variant == "main_model_titles")
    if changed:
        declaration.value = ast.parse("frozenset()", mode="eval").body
    provenance = {
        "source_sha256": hashlib.sha256(source).hexdigest(),
        "route_ast_sha256": ast_hash(function),
        "original_tasks_ast_sha256": original,
        "effective_tasks_ast_sha256": ast_hash(declaration.value),
        "changed_task_sets": changed,
    }
    module = ast.Module(
        body=[
            ast.ImportFrom(module="__future__", names=[ast.alias(name="annotations")], level=0),
            declaration,
            function,
        ],
        type_ignores=[],
    )
    return compile(ast.fix_missing_locations(module), SOURCE, "exec"), provenance


def forbidden(*args, **kwargs):
    raise AssertionError("undeclared dependency path")


def run_variant(source, variant):
    code, provenance = extract(source, variant)
    scenarios = [(p, t, f, "available") for p, t, f in product(PROVIDERS, TASKS, FAST)]
    scenarios += [(p, "title_generation", "different", "unavailable") for p in PROVIDERS]
    cells = []
    for provider, task, fast, availability in scenarios:
        calls, fast_calls, fallback_calls = [], [], []
        main_client, fallback_client = object(), object()
        runtime = {
            "provider": provider,
            "model": "main-model",
            "api_key": "fixture-key",
            "api_mode": "chat_completions",
        }
        before = copy.deepcopy(runtime)

        def fast_model(provider_id, *, prefer_fast=False, _calls=fast_calls, _value=FAST[fast]):
            _calls.append([provider_id, prefer_fast])
            return _value

        def resolve(
            provider_id, model, _calls=calls, _available=availability, _client=main_client, **kwargs
        ):
            _calls.append([provider_id, model, kwargs])
            return (_client, model) if _available == "available" else (None, None)

        def fallback(
            task_name, provider_id, *, reason, _calls=fallback_calls, _client=fallback_client
        ):
            _calls.append([task_name, provider_id, reason])
            return _client, "fallback-model", "fixture-fallback"

        logger = SimpleNamespace(
            **{level: lambda *a, **k: None for level in ("debug", "info", "warning")}
        )
        namespace = {
            "logger": logger,
            "os": SimpleNamespace(getenv=lambda *a: ""),
            "_stale_base_url_warned": False,
            "_normalize_main_runtime": lambda value: dict(value),
            "_read_main_provider": forbidden,
            "_read_main_model": forbidden,
            "_get_aux_model_for_provider": fast_model,
            "_normalize_chain_label": lambda value: value,
            "_is_provider_unhealthy": lambda value: False,
            "resolve_provider_client": resolve,
            "_try_configured_fallback_chain": fallback,
            "_fallback_provider_from_label": lambda value: value,
            "_try_main_fallback_chain": forbidden,
            "_get_provider_chain": forbidden,
            "_resolve_moa_aggregator": forbidden,
            "_log_skip_unhealthy": forbidden,
        }
        exec(code, namespace)
        client, model, selected_provider = namespace["_resolve_auto_route"](runtime, task)
        cells.append(
            {
                "provider": provider,
                "task": task,
                "fast": fast,
                "availability": availability,
                "fast_calls": fast_calls,
                "resolve_calls": calls,
                "fallback_calls": fallback_calls,
                "selected": [
                    "main"
                    if client is main_client
                    else "fallback"
                    if client is fallback_client
                    else "unknown",
                    model,
                    selected_provider,
                ],
                "runtime_unchanged": runtime == before,
            }
        )
    return {"variant": variant, "provenance": provenance, "cells": cells}


def main():
    source = Path("/repo", SOURCE).read_bytes()
    observation = {
        "schema": "hermes-title-routing-v1",
        "variants": [run_variant(source, v) for v in ("original", "main_model_titles")],
    }
    print(json.dumps({"observation": observation}, separators=(",", ":")))


if __name__ == "__main__":
    main()
