"""Paired evaluation metrics for Calibrated Localizer-as-Agent-Tool and Anchoring Mitigation.

Compares matched agent runs under `none`, `raw_tool`, `calibrated_tool`, and
`calibrated_probe_tool` conditions, measuring:
- hit@k accuracy and paired rescues/harms,
- retrieval anchoring rate when the localizer misses (stratified by confidence band),
- turn and token efficiency gains, and
- calibration-conditioned utility.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np

from allfather.eval.metrics import paired_bootstrap


@dataclass(frozen=True, slots=True)
class AgentOutcome:
    instance_id: str
    repo: str
    hit: bool
    predictions: tuple[str, ...]
    turns: int
    prompt_tokens: int
    completion_tokens: int
    localizer_hit: bool | None = None
    localizer_top_k: tuple[str, ...] = ()
    confidence_band: str = "unknown"

    @property
    def total_tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens


def anchoring_overlap(predictions: tuple[str, ...], localizer_top_k: tuple[str, ...]) -> float:
    """Fraction of the agent's final predictions drawn from the localizer's top-k list."""
    if not predictions or not localizer_top_k:
        return 0.0
    loc = set(localizer_top_k)
    return sum(1 for p in predictions if p in loc) / len(predictions)


def summarize_condition(rows: list[AgentOutcome]) -> dict[str, Any]:
    if not rows:
        return {"n": 0}
    hits = np.array([1.0 if r.hit else 0.0 for r in rows])
    turns = np.array([float(r.turns) for r in rows])
    tokens = np.array([float(r.total_tokens) for r in rows])

    loc_miss = [r for r in rows if r.localizer_hit is False]
    anchored_miss = [
        r for r in loc_miss if not r.hit and anchoring_overlap(r.predictions, r.localizer_top_k) > 0
    ]
    recovered_miss = [r for r in loc_miss if r.hit]

    by_band: dict[str, dict[str, Any]] = {}
    for band in sorted({r.confidence_band for r in rows}):
        sub = [r for r in rows if r.confidence_band == band]
        sub_miss = [r for r in sub if r.localizer_hit is False]
        sub_anch = [
            r
            for r in sub_miss
            if not r.hit and anchoring_overlap(r.predictions, r.localizer_top_k) > 0
        ]
        by_band[band] = {
            "n": len(sub),
            "hit_rate": round(sum(r.hit for r in sub) / len(sub), 4),
            "mean_turns": round(sum(r.turns for r in sub) / len(sub), 2),
            "mean_tokens": round(sum(r.total_tokens for r in sub) / len(sub), 1),
            "localizer_misses": len(sub_miss),
            "anchoring_failure_rate": (
                round(len(sub_anch) / len(sub_miss), 4) if sub_miss else None
            ),
        }

    return {
        "n": len(rows),
        "hit_rate": round(float(hits.mean()), 4),
        "mean_turns": round(float(turns.mean()), 2),
        "median_turns": round(float(np.median(turns)), 2),
        "mean_tokens": round(float(tokens.mean()), 1),
        "median_tokens": round(float(np.median(tokens)), 1),
        "localizer_misses": len(loc_miss),
        "miss_recovery_rate": (round(len(recovered_miss) / len(loc_miss), 4) if loc_miss else None),
        "anchoring_failure_rate": (
            round(len(anchored_miss) / len(loc_miss), 4) if loc_miss else None
        ),
        "by_confidence_band": by_band,
    }


def compare_conditions(
    baseline: list[AgentOutcome],
    treatment: list[AgentOutcome],
    *,
    seed: int = 0,
) -> dict[str, Any]:
    """Paired bootstrap comparison of hit rate, turns, tokens, and miss-anchoring harm."""
    by_a = {r.instance_id: r for r in baseline}
    by_b = {r.instance_id: r for r in treatment}
    shared = sorted(by_a.keys() & by_b.keys())
    if not shared:
        raise ValueError("no shared instance_ids between baseline and treatment")

    a_rows = [by_a[i] for i in shared]
    b_rows = [by_b[i] for i in shared]

    hit_diff = paired_bootstrap(
        np.array([1.0 if r.hit else 0.0 for r in a_rows]),
        np.array([1.0 if r.hit else 0.0 for r in b_rows]),
        seed=seed,
    )
    turn_diff = paired_bootstrap(
        np.array([float(r.turns) for r in a_rows]),
        np.array([float(r.turns) for r in b_rows]),
        seed=seed,
    )
    token_diff = paired_bootstrap(
        np.array([float(r.total_tokens) for r in a_rows]),
        np.array([float(r.total_tokens) for r in b_rows]),
        seed=seed,
    )

    miss_shared = [
        i for i in shared if by_b[i].localizer_hit is False or by_a[i].localizer_hit is False
    ]
    anchoring_harms = sum(1 for i in miss_shared if by_a[i].hit and not by_b[i].hit)
    anchoring_rescues = sum(1 for i in miss_shared if not by_a[i].hit and by_b[i].hit)

    return {
        "shared_n": len(shared),
        "baseline": summarize_condition(a_rows),
        "treatment": summarize_condition(b_rows),
        "hit_rate_delta": {
            "delta": round(hit_diff.delta, 4),
            "ci95": [round(hit_diff.ci95[0], 4), round(hit_diff.ci95[1], 4)],
            "p_value": round(hit_diff.p_value, 4),
            "wins": hit_diff.wins,
            "losses": hit_diff.losses,
        },
        "turns_delta": {
            "delta": round(turn_diff.delta, 3),
            "ci95": [round(turn_diff.ci95[0], 3), round(turn_diff.ci95[1], 3)],
            "p_value": round(turn_diff.p_value, 4),
        },
        "tokens_delta": {
            "delta": round(token_diff.delta, 1),
            "ci95": [round(token_diff.ci95[0], 1), round(token_diff.ci95[1], 1)],
            "p_value": round(token_diff.p_value, 4),
        },
        "on_localizer_misses": {
            "n": len(miss_shared),
            "rescues": anchoring_rescues,
            "harms": anchoring_harms,
        },
    }
