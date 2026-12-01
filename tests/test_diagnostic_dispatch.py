import copy
import hashlib
import runpy

import pytest

from allfather.diagnosis.dispatch import verify_dispatch
from scripts import diagnostic_reproduce as pilot

# Authored source fixture. Real repository code executes only inside the container.
FIXTURE = rb"""
raise AssertionError("module initialization must not execute")
class Docx(ExternalBase):
    def __call__(self, filename, binary=None):
        self.doc = Document(filename) if not binary else Document(BytesIO(binary))

def chunk(filename, binary=None, callback=None):
    if re.search(r"\.pdf$", filename, re.IGNORECASE):
        by_plaintext(filename=filename, binary=binary, parse_method="manual")
    elif re.search(r"\.docx?$", filename, re.IGNORECASE):
        Docx()(filename, binary)
    else:
        raise NotImplementedError("file type not supported yet(pdf and docx supported)")
"""
SHA = hashlib.sha256(FIXTURE).hexdigest()


@pytest.fixture(scope="module")
def harness():
    return runpy.run_path(str(pilot.ROOT / "data/research/probes/ragflow_manual_controls.py"))


@pytest.fixture
def evidence(harness):
    return {
        "schema": "ragflow-manual-dispatch-v1",
        "variants": [harness["run_variant"](FIXTURE, v) for v in ("original", "docx_only")],
    }


def test_dispatch_repair_preserves_docx_pdf_and_payload_forwarding(evidence):
    result = verify_dispatch(evidence, SHA)
    assert result["status"] == "component_wiring_reproduced"
    assert result["matched_checks"] == result["required_checks"] == 36
    assert not result["runtime_symptom_reproduced"] and not result["training_eligible"]
    before, after = evidence["variants"]
    for left, right in zip(before["cells"], after["cells"], strict=True):
        if left["filename"].lower().endswith(".doc"):
            assert left["boundaries"][0]["route"] == "Document"
            assert right["status"] == "unsupported" and not right["boundaries"]
        else:
            assert left == right


@pytest.mark.parametrize(
    "mutation", ["missing", "duplicate", "source", "ast", "unchanged", "scope"]
)
def test_dispatch_rejects_incomplete_or_misbound_controls(evidence, mutation):
    value = copy.deepcopy(evidence)
    variant = value["variants"][1]
    if mutation == "missing":
        variant["cells"].pop()
    elif mutation == "duplicate":
        variant["cells"][0] = variant["cells"][1]
    elif mutation == "source":
        variant["provenance"]["source_sha256"] = "0" * 64
    elif mutation == "ast":
        variant["provenance"]["docx_call_ast_sha256"] = "0" * 64
    elif mutation == "unchanged":
        variant["provenance"]["effective_chunk_ast_sha256"] = variant["provenance"][
            "original_chunk_ast_sha256"
        ]
    else:
        variant["provenance"]["changed_patterns"] = 2
    with pytest.raises(ValueError):
        verify_dispatch(value, SHA)


@pytest.mark.parametrize("mutation", ["clear_all", "bytes", "extra_call", "error"])
def test_dispatch_does_not_accept_broken_neighboring_behavior(evidence, mutation):
    cell = next(
        c
        for c in evidence["variants"][1]["cells"]
        if c["filename"] == "report.docx" and c["payload"] == "ole_header"
    )
    if mutation == "clear_all":
        cell.update(status="unsupported", boundaries=[])
    elif mutation == "bytes":
        cell["boundaries"][0]["value_hex"] = ""
    elif mutation == "extra_call":
        cell["boundaries"] *= 2
    else:
        cell.update(status="error", message="unrelated crash")
    assert verify_dispatch(evidence, SHA)["status"] == "controls_failed"


def test_extraction_rejects_changed_pattern_and_does_not_swallow_other_errors(harness):
    with pytest.raises(ValueError, match="pattern"):
        harness["extract"](FIXTURE.replace(b"docx?$", b"docx$"), "docx_only")
    broken = FIXTURE.replace(
        b"self.doc = Document(filename) if not binary else Document(BytesIO(binary))",
        b'raise RuntimeError("unrelated")',
    )
    with pytest.raises(RuntimeError, match="unrelated"):
        harness["run_variant"](broken, "original")


def test_collection_routes_to_dispatch_verifier(evidence, tmp_path, monkeypatch):
    monkeypatch.setattr(pilot, "Snapshot", lambda *args: object())
    monkeypatch.setattr(
        pilot.docker_runner,
        "execute",
        lambda *args: {
            "status": "ok",
            "observation": evidence,
            "snapshot": {"files": [{"path": "rag/app/manual.py", "sha256": SHA}]},
        },
    )
    case = {"id": "fixture", "repo": "example/project", "base_commit": "a" * 40}
    entry = {
        "script": "data/research/probes/ragflow_manual_controls.py",
        "source_paths": ["rag/app/manual.py"],
        "verifier": "ragflow-manual-dispatch-v1",
    }
    result = pilot.collect(case, entry, tmp_path, {"image_id": "sha256:" + "a" * 64})
    assert result["status"] == "component_wiring_reproduced"
