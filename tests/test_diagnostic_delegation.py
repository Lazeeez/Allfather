import copy
import hashlib
import runpy
import sys

import pytest

from allfather.diagnosis.delegation import verify_delegation
from scripts import diagnostic_reproduce as pilot

# Authored fixture only. Real repository source executes only in the bounded container.
FIXTURE = b"""raise AssertionError("whole module must not execute")
def _build_child_agent(task_index, goal: UnknownAnnotation, context, toolsets, model,
                       max_iterations, task_count, parent_agent, override_provider=None):
    from run_agent import AIAgent
    parent_fallback = getattr(parent_agent, "_fallback_chain", None) or None
    return AIAgent(
        fallback_model=parent_fallback,
        provider=override_provider or parent_agent.provider,
        model=model or parent_agent.model,
        providers_allowed=None if override_provider else parent_agent.providers_allowed,
        quiet_mode=True,
    )
"""
SHA = hashlib.sha256(FIXTURE).hexdigest()


@pytest.fixture(scope="module")
def harness():
    return runpy.run_path(str(pilot.ROOT / "data/research/probes/hermes_delegation_controls.py"))


@pytest.fixture
def evidence(harness):
    before = {
        k: sys.modules.get(k)
        for k in ("run_agent", "agent.delegation_context", "hermes_cli.lifecycle")
    }
    result = {
        "schema": "hermes-delegation-wiring-v1",
        "variants": [
            harness["run_variant"](FIXTURE, v) for v in ("original", "clear_pinned_fallback")
        ],
    }
    assert {k: sys.modules.get(k) for k in before} == before
    return result


def test_wiring_matrix_preserves_unpinned_and_clears_provider_pins(evidence):
    result = verify_delegation(evidence, SHA)
    assert result["status"] == "component_wiring_reproduced"
    assert result["matched_checks"] == result["required_checks"] == 36
    assert not result["runtime_symptom_reproduced"] and not result["training_eligible"]
    for variant in evidence["variants"]:
        for cell in variant["cells"]:
            if cell["chain"] == "configured" and cell["provider_override"] == "same":
                assert bool(cell["received"]["fallback_model"]) == (
                    variant["variant"] == "original"
                )


@pytest.mark.parametrize("mutation", ["missing", "duplicate", "hash", "unchanged_repair", "scope"])
def test_wiring_verifier_rejects_incomplete_or_misbound_evidence(evidence, mutation):
    value = copy.deepcopy(evidence)
    variant = value["variants"][1]
    if mutation == "missing":
        variant["cells"].pop()
    elif mutation == "duplicate":
        variant["cells"][0] = copy.deepcopy(variant["cells"][1])
    elif mutation == "hash":
        variant["provenance"]["source_sha256"] = "0" * 64
    elif mutation == "unchanged_repair":
        variant["provenance"]["effective_function_ast_sha256"] = value["variants"][0]["provenance"][
            "effective_function_ast_sha256"
        ]
    else:
        variant["provenance"]["changed_assignments"] = 2
    with pytest.raises(ValueError):
        verify_delegation(value, SHA)


@pytest.mark.parametrize("mutation", ["parent", "extra_call", "blanket_clear", "wrong_model"])
def test_wrong_constructor_behavior_is_not_a_reproduction(evidence, mutation):
    cell = next(
        c
        for c in evidence["variants"][1]["cells"]
        if c["chain"] == "configured" and c["provider_override"] == "inherit"
    )
    if mutation == "parent":
        cell["parent_unchanged"] = False
    elif mutation == "extra_call":
        cell["constructor_calls"] = 2
    elif mutation == "blanket_clear":
        cell["received"]["fallback_model"] = None
    else:
        cell["received"]["model"] = "unexpected"
    assert verify_delegation(evidence, SHA)["status"] == "controls_failed"


def test_extraction_guards_the_intervention_scope(harness):
    with pytest.raises(ValueError, match="precondition"):
        harness["extract"](
            FIXTURE.replace(b'getattr(parent_agent, "_fallback_chain", None) or None', b"None"),
            "original",
        )
    with pytest.raises(ValueError, match="forwarding"):
        harness["extract"](
            FIXTURE.replace(b"fallback_model=parent_fallback", b"fallback_model=None"), "original"
        )
    with pytest.raises(ValueError, match="one child builder"):
        harness["extract"](FIXTURE.replace(b"def _build_child_agent", b"def another"), "original")
