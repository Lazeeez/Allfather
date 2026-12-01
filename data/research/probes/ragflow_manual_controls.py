"""Execute extracted dispatch and Docx call with parser-boundary doubles in a container.

The byte fixtures are headers, not valid documents. No python-docx, OCR, models or
application initialization is run; observations stop at the parser boundary.
"""

import ast
import hashlib
import json
import re
from io import BytesIO
from itertools import product
from pathlib import Path
from types import SimpleNamespace

SOURCE = "rag/app/manual.py"
FILENAMES = (
    "report.doc",
    "report.DOC",
    "report.docx",
    "report.DOCX",
    "report.pdf",
    "report.docx.bak",
)
PAYLOADS = {
    "path": None,
    "ole_header": bytes.fromhex("d0cf11e0a1b11ae1"),
    "zip_header": b"PK\x03\x04",
}


def ast_hash(node):
    return hashlib.sha256(ast.dump(node, include_attributes=False).encode()).hexdigest()


def extract(source, variant):
    if variant not in {"original", "docx_only"}:
        raise ValueError("unknown dispatch variant")
    tree = ast.parse(source)
    chunks = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "chunk"]
    classes = [n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "Docx"]
    if len(chunks) != 1 or len(classes) != 1:
        raise ValueError("expected one chunk function and Docx class")
    calls = [n for n in classes[0].body if isinstance(n, ast.FunctionDef) and n.name == "__call__"]
    if len(calls) != 1 or chunks[0].decorator_list or calls[0].decorator_list:
        raise ValueError("unexpected extraction scope")
    chunk, call = chunks[0], calls[0]
    original = ast_hash(chunk)
    patterns = [
        n.args[0]
        for n in ast.walk(chunk)
        if isinstance(n, ast.Call)
        and isinstance(n.func, ast.Attribute)
        and isinstance(n.func.value, ast.Name)
        and n.func.value.id == "re"
        and n.func.attr == "search"
        and n.args
        and isinstance(n.args[0], ast.Constant)
        and n.args[0].value == r"\.docx?$"
    ]
    if len(patterns) != 1:
        raise ValueError("expected exactly one legacy DOC/DOCX dispatch pattern")
    changed = int(variant == "docx_only")
    if changed:
        patterns[0].value = r"\.docx$"
    provenance = {
        "source_sha256": hashlib.sha256(source).hexdigest(),
        "original_chunk_ast_sha256": original,
        "effective_chunk_ast_sha256": ast_hash(chunk),
        "docx_call_ast_sha256": ast_hash(call),
        "changed_patterns": changed,
    }
    # Do not import the module or inherit its external parser base class.
    wrapper = ast.ClassDef(name="Docx", bases=[], keywords=[], body=[call], decorator_list=[])
    module = ast.Module(
        body=[
            ast.ImportFrom(module="__future__", names=[ast.alias(name="annotations")], level=0),
            wrapper,
            chunk,
        ],
        type_ignores=[],
    )
    return compile(ast.fix_missing_locations(module), SOURCE, "exec"), provenance


class BoundaryReached(Exception):
    pass


def run_variant(source, variant):
    code, provenance = extract(source, variant)
    cells = []
    for filename, payload_name in product(FILENAMES, PAYLOADS):
        binary = PAYLOADS[payload_name]
        boundaries = []

        def document(value, _boundaries=boundaries):
            observed = {"route": "Document"}
            if isinstance(value, BytesIO):
                observed.update(input_kind="bytes", value_hex=value.getvalue().hex())
            elif isinstance(value, str):
                observed.update(input_kind="path", value=value)
            else:
                raise TypeError("unexpected Document input")
            _boundaries.append(observed)
            raise BoundaryReached

        def pdf(*, _boundaries=boundaries, **kwargs):
            _boundaries.append(
                {
                    "route": "pdf",
                    "filename": kwargs["filename"],
                    "binary_hex": kwargs["binary"].hex() if kwargs["binary"] is not None else None,
                    "parse_method": kwargs["parse_method"],
                }
            )
            raise BoundaryReached

        namespace = {
            "re": re,
            "BytesIO": BytesIO,
            "Document": document,
            "MAXIMUM_PAGE_NUMBER": 100000,
            "rag_tokenizer": SimpleNamespace(
                tokenize=lambda s: s, fine_grained_tokenize=lambda s: s
            ),
            "normalize_layout_recognizer": lambda value: (value, None),
            "PARSERS": {"deepdoc": pdf},
            "by_plaintext": pdf,
            "Pdf": object,
        }
        exec(code, namespace)
        try:
            namespace["chunk"](filename, binary=binary, callback=lambda *a, **k: None)
        except BoundaryReached:
            status = "parser_boundary"
        except NotImplementedError as error:
            status = "unsupported"
            message = str(error)
        else:
            raise AssertionError("dispatch returned without reaching a declared boundary")
        cell = {
            "filename": filename,
            "payload": payload_name,
            "status": status,
            "boundaries": boundaries,
        }
        if status == "unsupported":
            cell["message"] = message
        cells.append(cell)
    return {"variant": variant, "provenance": provenance, "cells": cells}


def main():
    source = Path("/repo", SOURCE).read_bytes()
    observation = {
        "schema": "ragflow-manual-dispatch-v1",
        "variants": [run_variant(source, v) for v in ("original", "docx_only")],
    }
    print(json.dumps({"observation": observation}, separators=(",", ":")))


if __name__ == "__main__":
    main()
