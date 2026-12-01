"""Verify constructor-wiring controls without claiming runtime provider substitution."""

from __future__ import annotations

from itertools import product

SOURCE = "tools/delegate_tool.py"
CHAINS = {
    "absent": None,
    "empty": [],
    "configured": [{"provider": "fallback-provider", "model": "fallback-model"}],
}
PROVIDERS = {"inherit": None, "same": "parent-provider", "different": "child-provider"}
MODELS = {"inherit": None, "override": "child-model"}


def verify_delegation(observation: dict, source_sha256: str) -> dict:
    if observation["schema"] != "hermes-delegation-wiring-v1":
        raise ValueError("unexpected wiring schema")
    variants = observation["variants"]
    if len(variants) != 2 or {v["variant"] for v in variants} != {
        "original",
        "clear_pinned_fallback",
    }:
        raise ValueError("both original and candidate-repair controls required")
    expected_cells = set(product(CHAINS, PROVIDERS, MODELS))
    checks, original_hashes, effective = [], set(), {}
    for variant in variants:
        name = variant["variant"]
        provenance = variant["provenance"]
        if provenance["source_sha256"] != source_sha256 or provenance["changed_assignments"] != int(
            name != "original"
        ):
            raise ValueError("source identity or repair scope differs")
        original_hashes.add(provenance["original_function_ast_sha256"])
        effective[name] = provenance["effective_function_ast_sha256"]
        cells = variant["cells"]
        if (
            len(cells) != 18
            or {(c["chain"], c["provider_override"], c["model_override"]) for c in cells}
            != expected_cells
        ):
            raise ValueError("missing or duplicate constructor controls")
        for cell in cells:
            pinned = cell["provider_override"] != "inherit"
            fallback = None if pinned and name != "original" else CHAINS[cell["chain"]] or None
            expected = {
                "fallback_model": fallback,
                "provider": PROVIDERS[cell["provider_override"]] or "parent-provider",
                "model": MODELS[cell["model_override"]] or "parent-model",
                "providers_allowed": None if pinned else ["parent-route"],
                "quiet_mode": True,
            }
            checks.append(
                {
                    "variant": name,
                    "chain": cell["chain"],
                    "provider_override": cell["provider_override"],
                    "model_override": cell["model_override"],
                    "matched": cell["received"] == expected
                    and cell["constructor_calls"] == 1
                    and cell["parent_unchanged"] is True,
                }
            )
    if (
        len(original_hashes) != 1
        or effective["original"] not in original_hashes
        or effective["original"] == effective["clear_pinned_fallback"]
    ):
        raise ValueError("unexpected original/candidate AST identities")
    return {
        "status": "component_wiring_reproduced"
        if all(c["matched"] for c in checks)
        else "controls_failed",
        "matched_checks": sum(c["matched"] for c in checks),
        "required_checks": 36,
        "checks": checks,
        "scope": "Actual extracted child builder with dependency doubles and an intercepted AIAgent constructor. Confirms fallback configuration forwarding, not runtime activation, silent model substitution, model quality or full application behavior.",
        "runtime_symptom_reproduced": False,
        "training_eligible": False,
    }
