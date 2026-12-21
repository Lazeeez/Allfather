"""Component reproduction using six extracted methods; never import the full application.

Run only inside the isolated repository runner. The candidate repair is locally authored
from the report: explicitly decode three config files as UTF-8. No upstream patch is used.
"""

import ast
import copy
import hashlib
import json
import locale
import logging
import subprocess
import sys
import tempfile
from functools import cached_property
from pathlib import Path
from typing import Any

SOURCE = Path("/repo/machine-learning/immich_ml/models/clip/textual.py")
LOADERS = ("model_cfg", "tokenizer_file", "tokenizer_cfg")
PROPERTIES = ("model_cfg_path", "tokenizer_file_path", "tokenizer_cfg_path")


def extract(raw, variant):
    if variant not in {"original", "explicit_utf8"}:
        raise ValueError("unknown variant")
    tree = ast.parse(raw, filename=str(SOURCE))
    classes = [
        n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "BaseCLIPTextualEncoder"
    ]
    if len(classes) != 1:
        raise ValueError("expected exactly one source class")
    methods = [
        copy.deepcopy(n)
        for n in classes[0].body
        if isinstance(n, ast.FunctionDef) and n.name in (*LOADERS, *PROPERTIES)
    ]
    if sorted(n.name for n in methods) != sorted((*LOADERS, *PROPERTIES)):
        raise ValueError("source method set changed")
    original_ast = hashlib.sha256(
        ast.dump(ast.Module(body=methods, type_ignores=[])).encode()
    ).hexdigest()
    changed = 0
    for node in methods:
        if node.name not in LOADERS:
            continue
        calls = [
            n
            for n in ast.walk(node)
            if isinstance(n, ast.Call)
            and isinstance(n.func, ast.Attribute)
            and n.func.attr == "open"
        ]
        expected_path = PROPERTIES[LOADERS.index(node.name)]
        if (
            len(calls) != 1
            or ast.unparse(calls[0].func.value) != f"self.{expected_path}"
            or calls[0].args
            or calls[0].keywords
        ):
            raise ValueError("source open-call precondition changed")
        if variant == "explicit_utf8":
            calls[0].keywords.append(ast.keyword(arg="encoding", value=ast.Constant(value="utf-8")))
            changed += 1
    extracted = ast.ClassDef(
        name="ExtractedEncoder", bases=[], keywords=[], body=methods, decorator_list=[]
    )
    module = ast.fix_missing_locations(ast.Module(body=[extracted], type_ignores=[]))
    namespace = {
        "json": json,
        "Path": Path,
        "Any": Any,
        "cached_property": cached_property,
        "log": logging.getLogger("reproduction"),
    }
    exec(compile(module, str(SOURCE), "exec"), namespace)
    return namespace["ExtractedEncoder"], {
        "source_sha256": hashlib.sha256(raw).hexdigest(),
        "original_methods_ast_sha256": original_ast,
        "effective_ast_sha256": hashlib.sha256(ast.dump(module).encode()).hexdigest(),
        "changed_open_calls": changed,
        "extracted_methods": sorted(n.name for n in methods),
    }


def worker(locale_name, variant):
    # -X utf8=0 disables Python's implicit UTF-8 mode; setting LC_CTYPE after startup
    # avoids startup locale coercion. Actual file encoding is measured below.
    locale.setlocale(locale.LC_CTYPE, locale_name)
    encoder, provenance = extract(SOURCE.read_bytes(), variant)
    fixtures = {
        "ascii_json": b'{"marker":"plain"}',
        "utf8_json": '{"marker":"caf\u00e9 \u65e5\u672c"}'.encode("utf-8"),
        "malformed_json": b'{"marker":',
    }
    cells = []
    with tempfile.TemporaryDirectory(dir="/tmp", prefix="encoding-controls-") as directory:
        root = Path(directory)
        for fixture, raw in fixtures.items():
            for filename in ("config.json", "tokenizer.json", "tokenizer_config.json"):
                (root / filename).write_bytes(raw)
            with (root / "config.json").open() as handle:
                default_encoding = handle.encoding
            for method in LOADERS:
                # A fresh object prevents cached_property from masking changed inputs.
                instance = encoder()
                instance.cache_dir = instance.model_dir = root
                instance.model_name = "authored-config-fixture"
                cell = {
                    "fixture": fixture,
                    "method": method,
                    "fixture_sha256": hashlib.sha256(raw).hexdigest(),
                }
                try:
                    cell.update(status="ok", value=getattr(instance, method))
                except (UnicodeDecodeError, json.JSONDecodeError) as error:
                    cell.update(status="error", error=type(error).__name__)
                cells.append(cell)
    return {
        "locale": locale_name,
        "variant": variant,
        "default_encoding": default_encoding,
        "utf8_mode": sys.flags.utf8_mode,
        "python": sys.version,
        "provenance": provenance,
        "cells": cells,
    }


def main():
    if len(sys.argv) == 4 and sys.argv[1] == "--worker":
        print(json.dumps(worker(sys.argv[2], sys.argv[3]), ensure_ascii=True))
        return
    workers = []
    for locale_name in ("C", "C.UTF-8"):
        for variant in ("original", "explicit_utf8"):
            # These are bounded children inside the outer CPU/memory/time-limited container.
            completed = subprocess.run(
                [
                    sys.executable,
                    "-I",
                    "-S",
                    "-B",
                    "-X",
                    "utf8=0",
                    __file__,
                    "--worker",
                    locale_name,
                    variant,
                ],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=4,
                check=True,
            )
            workers.append(json.loads(completed.stdout))
    print(
        json.dumps({"observation": {"schema": "immich-encoding-component-v1", "workers": workers}})
    )


if __name__ == "__main__":
    main()
