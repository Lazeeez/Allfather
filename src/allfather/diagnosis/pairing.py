"""Check controlled shared-queue request/result ownership evidence, not NPU behavior."""

from itertools import product

POOL_PATH = "machine-learning/immich_ml/sessions/rknn/rknnpool.py"
SESSION_PATH = "machine-learning/immich_ml/sessions/rknn/__init__.py"
SCHEDULES = {
    "serial": ["A.put", "A.get", "B.put", "B.get"],
    "fifo": ["A.put", "B.put", "A.get", "B.get"],
    "reversed": ["A.put", "B.put", "B.get", "A.get"],
    "mirrored": ["B.put", "A.put", "A.get", "B.get"],
}


def verify_pairing(observation: dict, source_hashes: dict) -> dict:
    if observation["schema"] != "immich-rknn-pairing-component-v1":
        raise ValueError("unexpected pairing schema")
    variants = observation["variants"]
    if len(variants) != 2 or {v["variant"] for v in variants} != {"original", "owned_future"}:
        raise ValueError("missing or duplicate repair variant")
    if set(source_hashes) != {POOL_PATH, SESSION_PATH}:
        raise ValueError("pairing requires both pinned source files")
    checks, originals, effective = [], set(), set()
    for item in variants:
        variant, provenance = item["variant"], item["provenance"]
        if provenance["source_sha256"] != source_hashes:
            raise ValueError("source hash mismatch")
        if provenance["extracted_methods"] != [
            "RknnPoolExecutor.get",
            "RknnPoolExecutor.put",
            "RknnSession.run",
        ]:
            raise ValueError("unexpected extraction scope")
        edits = [] if variant == "original" else ["RknnPoolExecutor.put", "RknnSession.run"]
        if (
            provenance["edited_methods"] != edits
            or provenance["array_conversion"] != "identity-shim"
            or provenance["backend"] != "tagged-synthetic"
        ):
            raise ValueError("unexpected repair or dependency boundary")
        originals.add(provenance["original_methods_ast_sha256"])
        effective.add(provenance["effective_ast_sha256"])
        cells = item["cells"]
        if len(cells) != 8 or {(c["schedule"], c["backend_mode"]) for c in cells} != set(
            product(SCHEDULES, ("success", "error_a"))
        ):
            raise ValueError("missing or duplicate schedule controls")
        for cell in cells:
            schedule, mode = cell["schedule"], cell["backend_mode"]
            if cell["trace"] != SCHEDULES[schedule]:
                raise ValueError("actual execution order differs from declared schedule")
            if cell["submissions"] != 2 or cell["remaining_queue"] != 0:
                raise ValueError("missing submission or unconsumed queue entry")
            swapped = variant == "original" and schedule in {"reversed", "mirrored"}
            expected = {}
            for request in ("A", "B"):
                owner = ("B" if request == "A" else "A") if swapped else request
                expected[request] = (
                    {"status": "error", "error": "ValueError", "message": "backend failure for A"}
                    if mode == "error_a" and owner == "A"
                    else {"status": "ok", "value": ["result:" + owner]}
                )
            checks.append(
                {
                    "variant": variant,
                    "schedule": schedule,
                    "backend_mode": mode,
                    "expected_swapped": swapped,
                    "matched": cell["outcomes"] == expected,
                }
            )
    if len(originals) != 1 or len(effective) != 2:
        raise ValueError("inconsistent original extraction or unchanged repair")
    return {
        "status": "component_reproduced"
        if all(c["matched"] for c in checks)
        else "controls_failed",
        "matched_checks": sum(c["matched"] for c in checks),
        "required_checks": 16,
        "checks": checks,
        "scope": "Deterministically scheduled extracted pool/caller methods with tagged synthetic backend and identity array conversion. No NPU, real tensors, counter-race validation or full service.",
        "training_eligible": False,
    }
