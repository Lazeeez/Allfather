"""Extract the actual child builder; observe constructor wiring with explicit dependency doubles.

Run only in the bounded repository container. No real agent, provider, credentials,
session database, tools or lifecycle hooks are used. This does not activate runtime fallback.
"""

import ast
import copy
import hashlib
import json
import sys
import types
import weakref
from contextlib import nullcontext
from itertools import product
from pathlib import Path

SOURCE = "tools/delegate_tool.py"
CHAINS = {
    "absent": None,
    "empty": [],
    "configured": [{"provider": "fallback-provider", "model": "fallback-model"}],
}
PROVIDERS = {"inherit": None, "same": "parent-provider", "different": "child-provider"}
MODELS = {"inherit": None, "override": "child-model"}


def ast_hash(node):
    return hashlib.sha256(ast.dump(node, include_attributes=False).encode()).hexdigest()


def extract(source, variant):
    if variant not in {"original", "clear_pinned_fallback"}:
        raise ValueError("unknown control variant")
    tree = ast.parse(source)
    functions = [
        n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "_build_child_agent"
    ]
    if len(functions) != 1:
        raise ValueError("expected one child builder")
    function = copy.deepcopy(functions[0])
    if function.decorator_list:
        raise ValueError("unexpected builder decorators")
    original_hash = ast_hash(function)
    assignments = [
        n
        for n in ast.walk(function)
        if isinstance(n, ast.Assign)
        and any(isinstance(t, ast.Name) and t.id == "parent_fallback" for t in n.targets)
    ]
    expected = ast.parse('getattr(parent_agent, "_fallback_chain", None) or None', mode="eval").body
    if len(assignments) != 1 or ast_hash(assignments[0].value) != ast_hash(expected):
        raise ValueError("fallback assignment precondition changed")
    calls = [
        n
        for n in ast.walk(function)
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == "AIAgent"
    ]
    if len(calls) != 1 or not any(
        k.arg == "fallback_model"
        and isinstance(k.value, ast.Name)
        and k.value.id == "parent_fallback"
        for k in calls[0].keywords
    ):
        raise ValueError("child constructor forwarding precondition changed")
    changed = int(variant == "clear_pinned_fallback")
    if changed:
        assignments[0].value = ast.IfExp(
            test=ast.Name(id="override_provider", ctx=ast.Load()),
            body=ast.Constant(None),
            orelse=assignments[0].value,
        )
    ast.fix_missing_locations(function)
    provenance = {
        "source_sha256": hashlib.sha256(source).hexdigest(),
        "original_function_ast_sha256": original_hash,
        "effective_function_ast_sha256": ast_hash(function),
        "changed_assignments": changed,
    }
    module = ast.Module(
        body=[
            ast.ImportFrom(module="__future__", names=[ast.alias(name="annotations")], level=0),
            function,
        ],
        type_ignores=[],
    )
    return ast.fix_missing_locations(module), provenance


def run_variant(source, variant):
    module, provenance = extract(source, variant)
    constructor_calls = []

    def constructor(**kwargs):
        constructor_calls.append(copy.deepcopy(kwargs))
        return types.SimpleNamespace(session_id="fixture-child")

    run_agent = types.ModuleType("run_agent")
    run_agent.AIAgent = constructor
    delegation_context = types.ModuleType("agent.delegation_context")
    delegation_context.delegated_child_context = nullcontext
    lifecycle = types.ModuleType("hermes_cli.lifecycle")
    lifecycle.invoke_hook = lambda *a, **k: None
    stubs = {
        "run_agent": run_agent,
        "agent.delegation_context": delegation_context,
        "hermes_cli.lifecycle": lifecycle,
    }
    previous = {name: sys.modules.get(name) for name in stubs}
    sys.modules.update(stubs)
    namespace = {
        "weakref": weakref,
        "logger": types.SimpleNamespace(debug=lambda *a, **k: None, warning=lambda *a, **k: None),
        "_get_max_spawn_depth": lambda: 2,
        "_get_orchestrator_enabled": lambda: False,
        "_load_config": lambda: {},
        "_strip_blocked_tools": list,
        "_blocked_toolsets_for_role": lambda role: ["delegation"],
        "_resolve_workspace_hint": lambda parent: None,
        "_build_child_system_prompt": lambda *a, **k: "fixture prompt",
        "_build_child_progress_callback": lambda *a, **k: None,
        "_inherit_parent_base_url": lambda parent, url: url,
        "_resolve_child_credential_pool": lambda *a: None,
    }
    cells = []
    try:
        exec(compile(module, SOURCE, "exec"), namespace)
        for chain_name, provider_name, model_name in product(CHAINS, PROVIDERS, MODELS):
            parent = types.SimpleNamespace(
                _fallback_chain=copy.deepcopy(CHAINS[chain_name]),
                enabled_toolsets=[],
                model="parent-model",
                provider="parent-provider",
                base_url="https://parent.invalid",
                api_key="fixture-only",
                api_mode="chat_completions",
                providers_allowed=["parent-route"],
            )
            before = copy.deepcopy(vars(parent))
            constructor_calls.clear()
            namespace["_build_child_agent"](
                0,
                "fixture goal",
                None,
                None,
                MODELS[model_name],
                1,
                1,
                parent,
                override_provider=PROVIDERS[provider_name],
            )
            if len(constructor_calls) != 1:
                raise ValueError("expected exactly one intercepted constructor call")
            kwargs = constructor_calls[0]
            cells.append(
                {
                    "chain": chain_name,
                    "provider_override": provider_name,
                    "model_override": model_name,
                    "constructor_calls": len(constructor_calls),
                    "parent_unchanged": vars(parent) == before,
                    "received": {
                        k: kwargs[k]
                        for k in (
                            "fallback_model",
                            "provider",
                            "model",
                            "providers_allowed",
                            "quiet_mode",
                        )
                    },
                }
            )
    finally:
        for name, value in previous.items():
            if value is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = value
    return {"variant": variant, "provenance": provenance, "cells": cells}


def main():
    source = Path("/repo", SOURCE).read_bytes()
    observation = {
        "schema": "hermes-delegation-wiring-v1",
        "variants": [run_variant(source, v) for v in ("original", "clear_pinned_fallback")],
    }
    print(json.dumps({"observation": observation}, separators=(",", ":")))


if __name__ == "__main__":
    main()
