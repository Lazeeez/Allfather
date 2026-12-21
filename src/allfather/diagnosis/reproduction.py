"""Offline component-reproduction checks, separate from policy inputs and training labels."""

from __future__ import annotations

import codecs
import hashlib
from itertools import product

METHODS = ("model_cfg", "tokenizer_file", "tokenizer_cfg")
FIXTURES = {
    "ascii_json": (b'{"marker":"plain"}', {"marker": "plain"}),
    "utf8_json": (
        '{"marker":"caf\u00e9 \u65e5\u672c"}'.encode("utf-8"),
        {"marker": "caf\u00e9 \u65e5\u672c"},
    ),
    "malformed_json": (b'{"marker":', None),
}


def verify_encoding(observation: dict, source_sha256: str) -> dict:
    """Require the full crossed control matrix, actual encodings, and expected values/errors.

    A process exit of zero is insufficient. Missing/duplicate cells and environment
    mismatches fail closed; an unrelated exception never counts as the target failure.
    """
    if observation["schema"] != "immich-encoding-component-v1":
        raise ValueError("unexpected reproduction schema")
    workers = observation["workers"]
    expected_workers = set(product(("C", "C.UTF-8"), ("original", "explicit_utf8")))
    if len(workers) != 4 or {(w["locale"], w["variant"]) for w in workers} != expected_workers:
        raise ValueError("incomplete or duplicate environment/variant controls")
    checks = []
    original_hashes = set()
    effective_hashes = {"original": set(), "explicit_utf8": set()}
    for worker in workers:
        locale, variant = worker["locale"], worker["variant"]
        expected_encoding = "ascii" if locale == "C" else "utf-8"
        if (
            worker["utf8_mode"] != 0
            or codecs.lookup(worker["default_encoding"]).name != expected_encoding
        ):
            raise ValueError("actual runtime encoding does not match the declared control")
        provenance = worker["provenance"]
        if provenance["source_sha256"] != source_sha256:
            raise ValueError("executed source hash differs from the materialized snapshot")
        names = sorted((*METHODS, "model_cfg_path", "tokenizer_file_path", "tokenizer_cfg_path"))
        if provenance["extracted_methods"] != names or provenance["changed_open_calls"] != (
            3 if variant == "explicit_utf8" else 0
        ):
            raise ValueError("unexpected extraction or repair scope")
        original_hashes.add(provenance["original_methods_ast_sha256"])
        effective_hashes[variant].add(provenance["effective_ast_sha256"])
        cells = worker["cells"]
        if len(cells) != 9 or {(c["method"], c["fixture"]) for c in cells} != set(
            product(METHODS, FIXTURES)
        ):
            raise ValueError("incomplete or duplicate method/fixture controls")
        for cell in cells:
            raw, value = FIXTURES[cell["fixture"]]
            if cell["fixture_sha256"] != hashlib.sha256(raw).hexdigest():
                raise ValueError("fixture bytes differ from the declared control")
            expected_error = None
            if cell["fixture"] == "malformed_json":
                expected_error = "JSONDecodeError"
            elif cell["fixture"] == "utf8_json" and locale == "C" and variant == "original":
                expected_error = "UnicodeDecodeError"
            matched = (
                cell["status"] == "error"
                and cell.get("error") == expected_error
                and "value" not in cell
                if expected_error
                else cell["status"] == "ok" and cell.get("value") == value and "error" not in cell
            )
            checks.append(
                {
                    "locale": locale,
                    "variant": variant,
                    "method": cell["method"],
                    "fixture": cell["fixture"],
                    "expected": expected_error or "decoded_value",
                    "matched": matched,
                }
            )
    if (
        len(original_hashes) != 1
        or any(len(v) != 1 for v in effective_hashes.values())
        or effective_hashes["original"] == effective_hashes["explicit_utf8"]
    ):
        raise ValueError("inconsistent extracted code or unchanged repair")
    return {
        "status": "component_reproduced"
        if all(c["matched"] for c in checks)
        else "controls_failed",
        "matched_checks": sum(c["matched"] for c in checks),
        "required_checks": 36,
        "checks": checks,
        "scope": "Extracted config-loading methods with authored fixtures and a candidate repair; not full application reproduction or an independently validated reference cause.",
        "training_eligible": False,
    }
