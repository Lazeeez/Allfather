import copy
import hashlib
import runpy

import pytest

from allfather.diagnosis.title_routing import verify_title_routing
from scripts import diagnostic_reproduce as pilot

# Authored source fixture only; pinned repository code runs in the bounded container.
FIXTURE = b"""
raise AssertionError("module initialization must not execute")
_FAST_MODEL_TASKS: frozenset = frozenset({"title_generation"})
def _resolve_auto_route(main_runtime: UnknownType = None, task=None):
    runtime = _normalize_main_runtime(main_runtime)
    provider, model = runtime["provider"], runtime["model"]
    if task in _FAST_MODEL_TASKS:
        fast = _get_aux_model_for_provider(provider, prefer_fast=True)
        if fast and fast != model:
            model = fast
    client, resolved = resolve_provider_client(provider, model,
        explicit_base_url=None, explicit_api_key=runtime["api_key"], api_mode=runtime["api_mode"])
    if client is not None:
        return client, resolved or model, provider
    return _try_configured_fallback_chain(task, provider, reason="main provider unavailable")
"""
SHA = hashlib.sha256(FIXTURE).hexdigest()


@pytest.fixture(scope="module")
def harness():
    return runpy.run_path(str(pilot.ROOT / "data/research/probes/hermes_title_controls.py"))


@pytest.fixture
def evidence(harness):
    return {
        "schema": "hermes-title-routing-v1",
        "variants": [harness["run_variant"](FIXTURE, v) for v in ("original", "main_model_titles")],
    }


def test_title_routing_matrix_preserves_compression_and_fallback(evidence):
    result = verify_title_routing(evidence, SHA)
    assert result["status"] == "component_wiring_reproduced"
    assert result["matched_checks"] == result["required_checks"] == 28
    assert not result["runtime_symptom_reproduced"] and not result["training_eligible"]
    before, after = evidence["variants"]
    for original, repaired in zip(before["cells"], after["cells"], strict=True):
        if original["task"] == "compression":
            assert original == repaired
        elif original["availability"] == "available" and original["fast"] == "different":
            assert original["selected"][1] == "fast-model"
            assert repaired["selected"][1] == "main-model"
        elif original["availability"] == "unavailable":
            assert (
                original["selected"]
                == repaired["selected"]
                == ["fallback", "fallback-model", "fixture-fallback"]
            )


@pytest.mark.parametrize(
    "mutation", ["missing", "duplicate", "source", "route", "unchanged", "scope"]
)
def test_title_verifier_rejects_incomplete_or_misbound_evidence(evidence, mutation):
    value = copy.deepcopy(evidence)
    variant = value["variants"][1]
    if mutation == "missing":
        variant["cells"].pop()
    elif mutation == "duplicate":
        variant["cells"][0] = variant["cells"][1]
    elif mutation == "source":
        variant["provenance"]["source_sha256"] = "0" * 64
    elif mutation == "route":
        variant["provenance"]["route_ast_sha256"] = "0" * 64
    elif mutation == "unchanged":
        variant["provenance"]["effective_tasks_ast_sha256"] = variant["provenance"][
            "original_tasks_ast_sha256"
        ]
    else:
        variant["provenance"]["changed_task_sets"] = 2
    with pytest.raises(ValueError):
        verify_title_routing(value, SHA)


@pytest.mark.parametrize("mutation", ["model", "extra_call", "runtime", "credentials", "fallback"])
def test_title_verifier_rejects_incorrect_wiring(evidence, mutation):
    cell = evidence["variants"][1]["cells"][0]
    if mutation == "model":
        cell["selected"][1] = "wrong-model"
    elif mutation == "extra_call":
        cell["resolve_calls"] *= 2
    elif mutation == "runtime":
        cell["runtime_unchanged"] = False
    elif mutation == "credentials":
        cell["resolve_calls"][0][2]["explicit_api_key"] = "wrong-key"
    else:
        cell = evidence["variants"][1]["cells"][-1]
        cell["fallback_calls"] = []
    assert verify_title_routing(evidence, SHA)["status"] == "controls_failed"


def test_title_extraction_fails_closed_when_task_membership_changes(harness):
    with pytest.raises(ValueError, match="membership"):
        harness["extract"](
            FIXTURE.replace(b'{"title_generation"}', b'{"title_generation", "compression"}'),
            "main_model_titles",
        )
    with pytest.raises(AssertionError, match="undeclared"):
        harness["run_variant"](
            FIXTURE.replace(
                b"runtime = _normalize_main_runtime(main_runtime)",
                b"runtime = _read_main_provider()",
            ),
            "original",
        )


def test_collector_uses_title_routing_verifier(evidence, tmp_path, monkeypatch):
    monkeypatch.setattr(pilot, "Snapshot", lambda *args: object())
    monkeypatch.setattr(
        pilot.docker_runner,
        "execute",
        lambda *args: {
            "status": "ok",
            "observation": evidence,
            "snapshot": {"files": [{"path": "agent/auxiliary_client.py", "sha256": SHA}]},
        },
    )
    case = {"id": "fixture", "repo": "example/project", "base_commit": "a" * 40}
    entry = {
        "script": "data/research/probes/hermes_title_controls.py",
        "source_paths": ["agent/auxiliary_client.py"],
        "verifier": "hermes-title-routing-v1",
    }
    result = pilot.collect(case, entry, tmp_path, {"image_id": "sha256:" + "a" * 64})
    assert result["status"] == "component_wiring_reproduced"
