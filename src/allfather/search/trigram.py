"""Zoekt-style character trigram inverted index for sub-10ms literal & regex code search.

Extracts required 3-character literal trigrams from both plain-text queries and regex ASTs
(via Python's stdlib regex parser) and intersects posting lists before running regex
verification. Never produces false negatives: patterns with no required >=3-char literal
(e.g. `a|b` or `\\d+`) return `None` to signal a clean full-scan fallback.
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any

try:
    import re._parser as _re_parser  # Python 3.11+
except ImportError:  # pragma: no cover
    import sre_parse as _re_parser  # type: ignore[no-redef]

_LITERAL = _re_parser.LITERAL
_SUBPATTERN = _re_parser.SUBPATTERN
_BRANCH = _re_parser.BRANCH
_MAX_REPEAT = _re_parser.MAX_REPEAT
_MIN_REPEAT = _re_parser.MIN_REPEAT
_IN = _re_parser.IN
_NEGATE = _re_parser.NEGATE


def _trigrams_of(text: str) -> set[str]:
    low = text.lower()
    n = len(low)
    if n < 3:
        return set()
    return {low[i : i + 3] for i in range(n - 2)}


def _extract_runs(parsed: Any) -> tuple[list[str], list[list[frozenset[str]]]]:
    """Return (required_literal_runs, required_disjunction_groups) from a parsed regex AST."""
    runs: list[str] = []
    disjunctions: list[list[frozenset[str]]] = []
    cur: list[str] = []

    def _flush() -> None:
        if len(cur) >= 3:
            runs.append("".join(cur))
        cur.clear()

    for op, av in parsed:
        if op == _LITERAL:
            cur.append(chr(av).lower())
        elif op == _IN and len(av) == 1 and av[0][0] == _LITERAL:
            cur.append(chr(av[0][1]).lower())
        elif op == _SUBPATTERN:
            sub_runs, sub_disj = _extract_runs(av[3])
            # If the subpattern is purely a single literal run with no breaks, keep extending `cur`
            if len(av[3]) > 0 and all(item[0] == _LITERAL for item in av[3]) and not sub_disj:
                cur.extend(chr(item[1]).lower() for item in av[3])
            else:
                _flush()
                runs.extend(sub_runs)
                disjunctions.extend(sub_disj)
        elif op in (_MAX_REPEAT, _MIN_REPEAT):
            min_rep, max_rep, sub = av
            _flush()
            if min_rep >= 1:
                sub_runs, sub_disj = _extract_runs(sub)
                runs.extend(sub_runs)
                disjunctions.extend(sub_disj)
        elif op == _BRANCH:
            _flush()
            _, branches = av
            branch_sets: list[frozenset[str]] = []
            all_have_grams = True
            for br in branches:
                b_runs, _ = _extract_runs(br)
                grams: set[str] = set()
                for r in b_runs:
                    grams.update(_trigrams_of(r))
                if not grams:
                    all_have_grams = False
                    break
                branch_sets.append(frozenset(grams))
            if all_have_grams and branch_sets:
                disjunctions.append(branch_sets)
        else:
            _flush()
    _flush()
    return runs, disjunctions


def extract_regex_trigrams(
    pattern: str,
) -> tuple[frozenset[str], list[list[frozenset[str]]]] | None:
    """Extract required trigrams and branch disjunctions from a regex pattern.

    Returns `(required_and_trigrams, or_branch_groups)` or `None` if no trigram prefilter applies.
    """
    if not pattern or len(pattern) < 3:
        return None
    try:
        parsed = _re_parser.parse(pattern)
    except Exception:
        return None
    runs, disj = _extract_runs(parsed)
    req: set[str] = set()
    for r in runs:
        req.update(_trigrams_of(r))
    if not req and not disj:
        return None
    return frozenset(req), disj


class TrigramIndex:
    """Compact in-memory character trigram posting index over code units."""

    def __init__(self, texts: list[str]) -> None:
        self.num_docs = len(texts)
        postings: dict[str, set[int]] = defaultdict(set)
        for doc_id, text in enumerate(texts):
            low = text.lower()
            n = len(low)
            if n < 3:
                continue
            seen = {low[i : i + 3] for i in range(n - 2)}
            for gram in seen:
                postings[gram].add(doc_id)
        self._postings: dict[str, frozenset[int]] = {
            g: frozenset(ids) for g, ids in postings.items()
        }

    def _intersect(self, grams: frozenset[str]) -> set[int]:
        lists = [self._postings.get(g) for g in grams]
        if any(lst is None for lst in lists):
            return set()
        ordered = sorted((lst for lst in lists if lst is not None), key=len)
        acc = set(ordered[0])
        for nxt in ordered[1:]:
            acc.intersection_update(nxt)
            if not acc:
                break
        return acc

    def candidates_for_literal(self, literal: str) -> set[int] | None:
        grams = _trigrams_of(literal)
        if not grams:
            return None
        return self._intersect(frozenset(grams))

    def candidates_for_regex(self, pattern: str) -> set[int] | None:
        extracted = extract_regex_trigrams(pattern)
        if extracted is None:
            return None
        req, disj = extracted
        cand: set[int] | None = None
        if req:
            cand = self._intersect(req)
            if not cand:
                return set()
        for group in disj:
            union_ids: set[int] = set()
            for br_grams in group:
                union_ids.update(self._intersect(br_grams))
            if cand is None:
                cand = union_ids
            else:
                cand.intersection_update(union_ids)
            if not cand:
                return set()
        return cand
