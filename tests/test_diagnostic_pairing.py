import copy
import hashlib
import json
import runpy

import pytest

from allfather.diagnosis.pairing import POOL_PATH, SCHEDULES, SESSION_PATH, verify_pairing
from scripts import diagnostic_reproduce as pilot

# Authored fixture code only. Cached repository code is never executed on the test host.
POOL = b"""raise AssertionError('whole module must not run')
class RknnPoolExecutor:
    def put(self, inputs: UnknownArray) -> None:
        self.queue.put(self.pool.submit(self.func, self.rknn_pool[self.num % self.tpes], inputs))
        self.num += 1
    def get(self):
        if self.queue.empty():
            return None
        future = self.queue.get()
        return future.result()
"""
SESSION = b"""raise AssertionError('whole module must not run')
class RknnSession:
    def run(self, output_names, input_feed, run_options=None):
        input_data = [np.ascontiguousarray(value) for value in input_feed.values()]
        self.rknnpool.put(input_data)
        res = self.rknnpool.get()
        if res is None:
            raise RuntimeError('RKNN inference failed!')
        return res
"""
SOURCES = {POOL_PATH: POOL, SESSION_PATH: SESSION}
HASHES = {p: hashlib.sha256(raw).hexdigest() for p, raw in SOURCES.items()}


@pytest.fixture(scope="module")
def harness():
    return runpy.run_path(str(pilot.ROOT / "data/research/probes/immich_rknn_controls.py"))


@pytest.fixture(scope="module")
def evidence(harness):
    variants = []
    for variant in ("original", "owned_future"):
        pool, session, provenance = harness["extract"](SOURCES, variant)
        cells = [
            harness["exercise"](pool, session, schedule, mode, variant)
            for schedule in SCHEDULES
            for mode in ("success", "error_a")
        ]
        variants.append({"variant": variant, "provenance": provenance, "cells": cells})
    return {"schema": "immich-rknn-pairing-component-v1", "variants": variants}


def test_forced_interleavings_swap_results_and_exceptions_and_repair_preserves_owner(evidence):
    result = verify_pairing(evidence, HASHES)
    assert result["status"] == "component_reproduced"
    assert result["matched_checks"] == result["required_checks"] == 16
    assert not result["training_eligible"]
    original, repaired = evidence["variants"]
    for item in (original, repaired):
        for cell in item["cells"]:
            assert cell["trace"] == SCHEDULES[cell["schedule"]]
            assert cell["submissions"] == 2
            assert cell["remaining_queue"] == 0
    reversed_ok = next(
        c
        for c in original["cells"]
        if c["schedule"] == "reversed" and c["backend_mode"] == "success"
    )
    assert reversed_ok["outcomes"] == {
        "A": {"status": "ok", "value": ["result:B"]},
        "B": {"status": "ok", "value": ["result:A"]},
    }
    for item, receiver in ((original, "B"), (repaired, "A")):
        reversed_error = next(
            c
            for c in item["cells"]
            if c["schedule"] == "reversed" and c["backend_mode"] == "error_a"
        )
        assert reversed_error["outcomes"][receiver] == {
            "status": "error",
            "error": "ValueError",
            "message": "backend failure for A",
        }


@pytest.mark.parametrize(
    "failure",
    [
        "missing_variant",
        "duplicate_variant",
        "missing_cell",
        "duplicate_cell",
        "trace",
        "source",
        "extraction",
        "repair",
        "same_code",
        "backend",
        "array_conversion",
        "queue",
        "submission",
    ],
)
def test_invalid_pairing_evidence_fails_closed(evidence, failure):
    observed = copy.deepcopy(evidence)
    original = observed["variants"][0]
    cell = original["cells"][0]
    if failure == "missing_variant":
        observed["variants"].pop()
    elif failure == "duplicate_variant":
        observed["variants"][-1] = copy.deepcopy(original)
    elif failure == "missing_cell":
        original["cells"].pop()
    elif failure == "duplicate_cell":
        original["cells"][-1] = copy.deepcopy(cell)
    elif failure == "trace":
        cell["trace"] = SCHEDULES["reversed"]
    elif failure == "source":
        original["provenance"]["source_sha256"][POOL_PATH] = "a" * 64
    elif failure == "extraction":
        original["provenance"]["extracted_methods"].pop()
    elif failure == "repair":
        original["provenance"]["edited_methods"] = ["RknnPoolExecutor.put"]
    elif failure == "same_code":
        observed["variants"][1]["provenance"]["effective_ast_sha256"] = original["provenance"][
            "effective_ast_sha256"
        ]
    elif failure == "backend":
        original["provenance"]["backend"] = "real-npu"
    elif failure == "array_conversion":
        original["provenance"]["array_conversion"] = "numpy"
    elif failure == "queue":
        cell["remaining_queue"] = 1
    else:
        cell["submissions"] = 1
    with pytest.raises(ValueError):
        verify_pairing(observed, HASHES)


@pytest.mark.parametrize(
    "failure", ["unrelated_exception", "swallow_exception", "wrong_owner", "missing_result"]
)
def test_unrelated_failures_and_lost_results_do_not_establish_success(evidence, failure):
    observed = copy.deepcopy(evidence)
    original = observed["variants"][0]
    cell = next(
        c
        for c in original["cells"]
        if c["schedule"] == "reversed" and c["backend_mode"] == "error_a"
    )
    if failure == "unrelated_exception":
        cell["outcomes"]["B"]["error"] = "ImportError"
    elif failure == "swallow_exception":
        cell["outcomes"]["B"] = {"status": "ok", "value": None}
    elif failure == "wrong_owner":
        cell["outcomes"]["A"], cell["outcomes"]["B"] = cell["outcomes"]["B"], cell["outcomes"]["A"]
    else:
        del cell["outcomes"]["A"]
    result = verify_pairing(observed, HASHES)
    assert result["status"] == "controls_failed"
    assert result["matched_checks"] == 15


def test_extraction_preconditions_reject_changed_pairing_protocol(harness):
    with pytest.raises(ValueError, match="submission precondition"):
        harness["extract"](
            SOURCES | {POOL_PATH: POOL.replace(b"self.num += 1", b"self.num += 2")}, "owned_future"
        )
    with pytest.raises(ValueError, match="pairing precondition"):
        harness["extract"](
            SOURCES | {SESSION_PATH: SESSION.replace(b"res = self.rknnpool.get()", b"res = None")},
            "original",
        )
    with pytest.raises(ValueError, match="source methods"):
        harness["extract"](
            SOURCES | {POOL_PATH: POOL.replace(b"def get(self)", b"def removed(self)")}, "original"
        )


@pytest.mark.parametrize(
    "paths", [[POOL_PATH], [POOL_PATH, POOL_PATH], [POOL_PATH, SESSION_PATH, SESSION_PATH]]
)
def test_registry_requires_both_distinct_sources(tmp_path, paths):
    manifest = json.loads((pilot.ROOT / "data/research/diagnostic-natural-v1.json").read_bytes())
    cases = {c["id"]: c for c in manifest["cases"]}
    raw = json.loads((pilot.ROOT / "data/research/diagnostic-reproductions-v1.json").read_bytes())
    raw["cases"]["immich-app/immich#31143"]["source_paths"] = paths
    path = tmp_path / "registry.json"
    path.write_text(json.dumps(raw), encoding="utf-8")
    with pytest.raises(ValueError, match="source file set"):
        pilot.load_registry(path, cases)


def test_collection_dispatches_pairing_verifier_by_named_source_hashes(
    evidence, tmp_path, monkeypatch
):
    monkeypatch.setattr(pilot, "Snapshot", lambda *a: object())
    execution = {
        "status": "ok",
        "observation": evidence,
        "snapshot": {"files": [{"path": p, "sha256": HASHES[p]} for p in reversed(list(HASHES))]},
    }
    monkeypatch.setattr(pilot.docker_runner, "execute", lambda *a: execution)
    case = {"id": "example", "repo": "example/project", "base_commit": "a" * 40}
    entry = {
        "script": "data/research/probes/immich_rknn_controls.py",
        "source_paths": list(HASHES),
        "verifier": "immich-rknn-pairing-component-v1",
    }
    row = pilot.collect(case, entry, tmp_path, {"image_id": "sha256:" + "a" * 64})
    assert row["status"] == "component_reproduced"
    assert row["verification"]["matched_checks"] == 16
