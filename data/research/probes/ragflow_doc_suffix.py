"""Observe the issue-reported suffix expression without importing RAGFlow or its dependencies.

This probes the dispatch condition only, not an end-to-end .doc ingestion failure.
The issue itself supplied the path and the suspected regex; no fix is consulted.
"""

import ast
import json
import re
from pathlib import Path

path = Path("/repo/rag/app/manual.py")
tree = ast.parse(path.read_text(encoding="utf-8"))
expressions = []
for node in ast.walk(tree):
    if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
        continue
    if (
        not isinstance(node.func.value, ast.Name)
        or node.func.value.id != "re"
        or node.func.attr != "search"
    ):
        continue
    if not node.args or not isinstance(node.args[0], ast.Constant):
        continue
    pattern = node.args[0].value
    if isinstance(pattern, str) and "doc" in pattern:
        expressions.append(
            {
                "line": node.lineno,
                "pattern": pattern,
                "matches_doc": bool(re.search(pattern, "sample.doc")),
                "matches_docx": bool(re.search(pattern, "sample.docx")),
                "matches_pdf": bool(re.search(pattern, "sample.pdf")),
            }
        )
if not expressions:
    raise RuntimeError("no issue-matching suffix expression found in the pinned snapshot")
print(json.dumps({"observation": {"scope": "suffix-condition-only", "expressions": expressions}}))
