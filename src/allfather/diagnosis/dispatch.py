"""Validate parser dispatch without claiming successful document parsing."""

from __future__ import annotations

import re
from itertools import product

SOURCE = "rag/app/manual.py"
FILENAMES = (
    "report.doc",
    "report.DOC",
    "report.docx",
    "report.DOCX",
    "report.pdf",
    "report.docx.bak",
)
PAYLOADS = {"path": None, "ole_header": "d0cf11e0a1b11ae1", "zip_header": "504b0304"}


def verify_dispatch(observation: dict, source_sha256: str) -> dict:
    if observation["schema"] != "ragflow-manual-dispatch-v1":
        raise ValueError("unexpected dispatch schema")
    variants = observation["variants"]
    if len(variants) != 2 or {v["variant"] for v in variants} != {"original", "docx_only"}:
        raise ValueError("original and candidate-repair controls required")
    checks, originals, docx_hashes, effective = [], set(), set(), {}
    for variant in variants:
        name, provenance = variant["variant"], variant["provenance"]
        if provenance["source_sha256"] != source_sha256 or provenance["changed_patterns"] != int(
            name != "original"
        ):
            raise ValueError("source identity or repair scope differs")
        for field in (
            "original_chunk_ast_sha256",
            "effective_chunk_ast_sha256",
            "docx_call_ast_sha256",
        ):
            if not isinstance(provenance[field], str) or not re.fullmatch(
                "[0-9a-f]{64}", provenance[field]
            ):
                raise ValueError("invalid AST identity")
        originals.add(provenance["original_chunk_ast_sha256"])
        docx_hashes.add(provenance["docx_call_ast_sha256"])
        effective[name] = provenance["effective_chunk_ast_sha256"]
        cells = variant["cells"]
        if len(cells) != 18 or {(c["filename"], c["payload"]) for c in cells} != set(
            product(FILENAMES, PAYLOADS)
        ):
            raise ValueError("missing or duplicate dispatch controls")
        for cell in cells:
            filename, payload = cell["filename"], PAYLOADS[cell["payload"]]
            suffix = filename.rsplit(".", 1)[-1].lower()
            unsupported = suffix == "bak" or (suffix == "doc" and name == "docx_only")
            if unsupported:
                expected = []
            elif suffix == "pdf":
                expected = [
                    {
                        "route": "pdf",
                        "filename": filename,
                        "binary_hex": payload,
                        "parse_method": "manual",
                    }
                ]
            else:
                expected = [
                    {
                        "route": "Document",
                        **(
                            {"input_kind": "path", "value": filename}
                            if payload is None
                            else {"input_kind": "bytes", "value_hex": payload}
                        ),
                    }
                ]
            matched = cell["boundaries"] == expected and cell["status"] == (
                "unsupported" if unsupported else "parser_boundary"
            )
            matched = matched and (
                cell.get("message") == "file type not supported yet(pdf and docx supported)"
                if unsupported
                else "message" not in cell
            )
            checks.append(
                {
                    "variant": name,
                    "filename": filename,
                    "payload": cell["payload"],
                    "matched": matched,
                }
            )
    if (
        len(originals) != 1
        or len(docx_hashes) != 1
        or effective["original"] not in originals
        or effective["original"] == effective["docx_only"]
    ):
        raise ValueError("unexpected original/repair AST identities")
    return {
        "status": "component_wiring_reproduced"
        if all(c["matched"] for c in checks)
        else "controls_failed",
        "matched_checks": sum(c["matched"] for c in checks),
        "required_checks": 36,
        "checks": checks,
        "scope": "Extracted chunk and Docx.__call__ with parser-boundary doubles and header-only fixtures. Confirms dispatch and byte/path forwarding; no python-docx exception, successful document parse, OCR or full application behavior.",
        "runtime_symptom_reproduced": False,
        "training_eligible": False,
    }
