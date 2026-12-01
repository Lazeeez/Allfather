import copy
import hashlib
import json
import runpy
from itertools import product

import pytest

from allfather.diagnosis.reproduction import FIXTURES, METHODS, verify_encoding
from scripts import diagnostic_reproduce as pilot

SOURCE_HASH = "a" * 64


def evidence():
    workers = []
    for locale, variant in product(("C", "C.UTF-8"), ("original", "explicit_utf8")):
        cells = []
        for method, (fixture, (raw, value)) in product(METHODS, FIXTURES.items()):
            cell = {
                "method": method,
                "fixture": fixture,
                "fixture_sha256": hashlib.sha256(raw).hexdigest(),
            }
            if fixture == "malformed_json":
                cell.update(status="error", error="JSONDecodeError")
            elif fixture == "utf8_json" and (locale, variant) == ("C", "original"):
                cell.update(status="error", error="UnicodeDecodeError")
            else:
                cell.update(status="ok", value=copy.deepcopy(value))
            cells.append(cell)
        workers.append(
            {
                "locale": locale,
                "variant": variant,
                "default_encoding": "ANSI_X3.4-1968" if locale == "C" else "UTF-8",
                "utf8_mode": 0,
                "provenance": {
                    "source_sha256": SOURCE_HASH,
                    "original_methods_ast_sha256": "b" * 64,
                    "effective_ast_sha256": ("c" if variant == "original" else "d") * 64,
                    "changed_open_calls": 0 if variant == "original" else 3,
                    "extracted_methods": sorted(
                        (*METHODS, "model_cfg_path", "tokenizer_file_path", "tokenizer_cfg_path")
                    ),
                },
                "cells": cells,
            }
        )
    return {"schema": "immich-encoding-component-v1", "workers": workers}


def test_complete_controls_require_failure_repair_and_negative_controls():
    result = verify_encoding(evidence(), SOURCE_HASH)
    assert result["status"] == "component_reproduced"
    assert result["matched_checks"] == result["required_checks"] == 36
    assert not result["training_eligible"]
    assert sum(c["expected"] == "UnicodeDecodeError" for c in result["checks"]) == 3
    assert sum(c["expected"] == "JSONDecodeError" for c in result["checks"]) == 12


@pytest.mark.parametrize(
    "failure",
    [
        "missing_worker",
        "duplicate_worker",
        "missing_cell",
        "duplicate_cell",
        "wrong_encoding",
        "utf8_mode",
        "source",
        "fixture",
        "repair_count",
        "same_repair",
        "extraction",
    ],
)
def test_incomplete_or_misidentified_evidence_fails_closed(failure):
    observation = evidence()
    worker = observation["workers"][0]
    if failure == "missing_worker":
        observation["workers"].pop()
    elif failure == "duplicate_worker":
        observation["workers"][-1] = copy.deepcopy(worker)
    elif failure == "missing_cell":
        worker["cells"].pop()
    elif failure == "duplicate_cell":
        worker["cells"][-1] = copy.deepcopy(worker["cells"][0])
    elif failure == "wrong_encoding":
        worker["default_encoding"] = "utf-8"
    elif failure == "utf8_mode":
        worker["utf8_mode"] = 1
    elif failure == "source":
        worker["provenance"]["source_sha256"] = "e" * 64
    elif failure == "fixture":
        worker["cells"][0]["fixture_sha256"] = "e" * 64
    elif failure == "repair_count":
        worker["provenance"]["changed_open_calls"] = 3
    elif failure == "same_repair":
        for item in observation["workers"]:
            item["provenance"]["effective_ast_sha256"] = "c" * 64
    else:
        worker["provenance"]["extracted_methods"].pop()
    with pytest.raises(ValueError):
        verify_encoding(observation, SOURCE_HASH)


@pytest.mark.parametrize(
    "failure", ["unrelated_error", "wrong_value", "false_success", "suppressed_error"]
)
def test_zero_exit_or_any_exception_is_not_a_reproduction(failure):
    observation = evidence()
    cells = observation["workers"][0]["cells"]
    if failure == "unrelated_error":
        cells[1]["error"] = "ImportError"
    elif failure == "wrong_value":
        cells[0]["value"] = {"marker": "garbled"}
    elif failure == "false_success":
        cells[1].pop("error")
        cells[1].update(status="ok", value=FIXTURES["utf8_json"][1])
    else:
        cells[2].pop("error")
        cells[2].update(status="ok", value=None)
    result = verify_encoding(observation, SOURCE_HASH)
    assert result["status"] == "controls_failed"
    assert result["matched_checks"] == 35


def test_probe_extracts_actual_methods_and_limits_repair_to_three_open_calls(tmp_path):
    # Only authored fixture code runs on the test host; cached repository code stays in Docker.
    extract = runpy.run_path(str(pilot.ROOT / "data/research/probes/immich_encoding_controls.py"))[
        "extract"
    ]
    source = "raise AssertionError('whole module must not run')\nclass BaseCLIPTextualEncoder:\n"
    for method, prop, filename in zip(
        METHODS,
        ("model_cfg_path", "tokenizer_file_path", "tokenizer_cfg_path"),
        ("config.json", "tokenizer.json", "tokenizer_config.json"),
        strict=True,
    ):
        source += (
            f"    @property\n    def {prop}(self):\n        return self.cache_dir / '{filename}'\n"
        )
        source += f"    @cached_property\n    def {method}(self):\n        return json.load(self.{prop}.open())\n"
    original, original_meta = extract(source.encode(), "original")
    repaired, repaired_meta = extract(source.encode(), "explicit_utf8")
    assert (
        original_meta["original_methods_ast_sha256"] == repaired_meta["original_methods_ast_sha256"]
    )
    assert original_meta["effective_ast_sha256"] != repaired_meta["effective_ast_sha256"]
    assert original_meta["changed_open_calls"] == 0
    assert repaired_meta["changed_open_calls"] == 3
    for fixture, (raw, value) in FIXTURES.items():
        for filename in ("config.json", "tokenizer.json", "tokenizer_config.json"):
            (tmp_path / filename).write_bytes(raw)
        for cls in (original, repaired) if fixture == "ascii_json" else (repaired,):
            instance = cls()
            instance.cache_dir = tmp_path
            for method in METHODS:
                if fixture == "malformed_json":
                    with pytest.raises(json.JSONDecodeError):
                        getattr(instance, method)
                else:
                    assert getattr(instance, method) == value
    with pytest.raises(ValueError, match="precondition"):
        extract(source.replace(".open()", ".open(encoding='utf-8')").encode(), "original")
    with pytest.raises(ValueError, match="method set"):
        extract(source.replace("def model_cfg(self)", "def removed(self)").encode(), "original")


def test_registry_pins_scripts_and_rejects_case_or_commit_changes(tmp_path):
    manifest = json.loads((pilot.ROOT / "data/research/diagnostic-natural-v1.json").read_bytes())
    cases = {c["id"]: c for c in manifest["cases"]}
    path = pilot.ROOT / "data/research/diagnostic-reproductions-v1.json"
    assert len(pilot.load_registry(path, cases)) == 5
    raw = json.loads(path.read_bytes())
    local = tmp_path / "registry.json"
    entry = raw["cases"]["immich-app/immich#31075"]
    entry["script_sha256"] = "0" * 64
    local.write_text(json.dumps(raw), encoding="utf-8")
    with pytest.raises(ValueError, match="script changed"):
        pilot.load_registry(local, cases)
    with pytest.raises(ValueError, match="outside"):
        pilot.load_registry(path, {})
    cases["immich-app/immich#31075"]["base_commit"] = "0" * 40
    with pytest.raises(ValueError, match="commit differs"):
        pilot.load_registry(path, cases)


def test_plan_resume_and_summary_keep_unimplemented_cases(tmp_path, monkeypatch):
    monkeypatch.setattr(
        pilot.docker_runner, "resolve_image", lambda _: {"image_id": "sha256:" + "a" * 64}
    )
    original_collect = pilot.collect
    out = tmp_path / "out"
    args = ["--out", str(out)]

    def forbidden(*args, **kwargs):
        raise AssertionError("no collection on plan or resume")

    monkeypatch.setattr(pilot, "collect", forbidden)
    assert pilot.main([*args, "--plan-only"]) == 0
    assert not (out / "reproductions.jsonl").exists()
    seen = []

    def collect(case, entry, cache, image):
        seen.append(case["id"])
        if entry is None:
            return original_collect(case, entry, cache, image)
        return {
            "id": case["id"],
            "status": "component_wiring_reproduced"
            if entry["verifier"]
            in {
                "hermes-delegation-wiring-v1",
                "ragflow-manual-dispatch-v1",
                "hermes-title-routing-v1",
            }
            else "component_reproduced",
            "seconds": 1,
            "training_eligible": False,
        }

    monkeypatch.setattr(pilot, "collect", collect)
    assert pilot.main(args) == 0
    assert len(seen) == 6
    summary = json.loads((out / "summary.json").read_bytes())
    assert summary["cases"] == 6
    assert summary["case_statuses"] == {
        "not_implemented": 1,
        "component_reproduced": 2,
        "component_wiring_reproduced": 3,
    }
    assert summary["component_wiring_reproduced"] == 3
    assert summary["full_application_reproduced"] == 0
    assert not summary["training_eligible"]
    before = (out / "reproductions.jsonl").read_bytes()
    monkeypatch.setattr(pilot, "collect", forbidden)
    assert pilot.main(args) == 0
    assert (out / "reproductions.jsonl").read_bytes() == before
    raw = json.loads((pilot.ROOT / "data/research/diagnostic-reproductions-v1.json").read_bytes())
    raw["scope"] = "different protocol"
    changed = tmp_path / "changed.json"
    changed.write_text(json.dumps(raw), encoding="utf-8")
    with pytest.raises(ValueError, match="changed"):
        pilot.main([*args, "--registry", str(changed)])


@pytest.mark.parametrize("status", ["timeout", "nonzero_exit", "output_limit", "cleanup_error"])
def test_execution_failures_never_reach_the_verifier(tmp_path, monkeypatch, status):
    monkeypatch.setattr(pilot, "Snapshot", lambda *a: object())
    monkeypatch.setattr(pilot.docker_runner, "execute", lambda *a: {"status": status})

    def forbidden(*args):
        raise AssertionError("failed execution is not diagnostic evidence")

    monkeypatch.setattr(pilot, "verify_encoding", forbidden)
    case = {"id": "a", "repo": "example/project", "base_commit": "a" * 40}
    entry = {
        "script": "data/research/probes/immich_encoding_controls.py",
        "source_paths": ["main.py"],
    }
    result = pilot.collect(case, entry, tmp_path, {"image_id": "sha256:" + "a" * 64})
    assert result["status"] == "execution_failed"
    assert result["execution"]["status"] == status
    assert not result["training_eligible"]
