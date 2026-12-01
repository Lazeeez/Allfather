"""Validate auxiliary model routing; do not infer title quality or UI semantics."""

from __future__ import annotations

import re
from itertools import product

SOURCE = "agent/auxiliary_client.py"
PROVIDERS = ("opencode-zen", "opencode-go")
TASKS = ("title_generation", "compression")
FAST = {"absent": "", "same": "main-model", "different": "fast-model"}


def verify_title_routing(observation: dict, source_sha256: str) -> dict:
    if observation["schema"] != "hermes-title-routing-v1":
        raise ValueError("unexpected title-routing schema")
    variants = observation["variants"]
    if len(variants) != 2 or {v["variant"] for v in variants} != {"original", "main_model_titles"}:
        raise ValueError("original and candidate-repair controls required")
    expected = {(p, t, f, "available") for p, t, f in product(PROVIDERS, TASKS, FAST)}
    expected |= {(p, "title_generation", "different", "unavailable") for p in PROVIDERS}
    checks, route_hashes, originals, effective = [], set(), set(), {}
    for variant in variants:
        name, provenance = variant["variant"], variant["provenance"]
        if provenance["source_sha256"] != source_sha256 or provenance["changed_task_sets"] != int(
            name != "original"
        ):
            raise ValueError("source identity or repair scope differs")
        for field in (
            "route_ast_sha256",
            "original_tasks_ast_sha256",
            "effective_tasks_ast_sha256",
        ):
            if not isinstance(provenance[field], str) or not re.fullmatch(
                "[0-9a-f]{64}", provenance[field]
            ):
                raise ValueError("invalid AST identity")
        route_hashes.add(provenance["route_ast_sha256"])
        originals.add(provenance["original_tasks_ast_sha256"])
        effective[name] = provenance["effective_tasks_ast_sha256"]
        cells = variant["cells"]
        if (
            len(cells) != 14
            or {(c["provider"], c["task"], c["fast"], c["availability"]) for c in cells} != expected
        ):
            raise ValueError("missing or duplicate routing controls")
        for cell in cells:
            p, t, f = cell["provider"], cell["task"], cell["fast"]
            prefers_fast = name == "original" and t == "title_generation"
            model = (FAST[f] or "main-model") if prefers_fast else "main-model"
            fallback = cell["availability"] == "unavailable"
            matched = (
                cell["fast_calls"] == ([[p, True]] if prefers_fast else [])
                and cell["resolve_calls"]
                == [
                    [
                        p,
                        model,
                        {
                            "explicit_base_url": None,
                            "explicit_api_key": "fixture-key",
                            "api_mode": "chat_completions",
                        },
                    ]
                ]
                and cell["fallback_calls"]
                == ([[t, p, "main provider unavailable"]] if fallback else [])
                and cell["selected"]
                == (
                    ["fallback", "fallback-model", "fixture-fallback"]
                    if fallback
                    else ["main", model, p]
                )
                and cell["runtime_unchanged"] is True
            )
            checks.append(
                {
                    "provider": p,
                    "task": t,
                    "fast": f,
                    "availability": cell["availability"],
                    "variant": name,
                    "matched": matched,
                }
            )
    if (
        len(route_hashes) != 1
        or len(originals) != 1
        or effective["original"] not in originals
        or effective["original"] == effective["main_model_titles"]
    ):
        raise ValueError("unexpected route/task-set AST identities")
    return {
        "status": "component_wiring_reproduced"
        if all(c["matched"] for c in checks)
        else "controls_failed",
        "matched_checks": sum(c["matched"] for c in checks),
        "required_checks": 28,
        "checks": checks,
        "scope": "Extracted auto-route and task set with fake provider lookup/resolution/fallback. Confirms model selection, compression preservation and declared fallback wiring; no real catalog, provider defaults, UI override handling, generation, JSON conformance, latency or title-quality measurement.",
        "runtime_symptom_reproduced": False,
        "training_eligible": False,
    }
