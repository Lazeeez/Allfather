"""Offline supervision only. Future observations and labels stay out of policy inputs."""

from __future__ import annotations

import math

from allfather.diagnosis.policy import FEATURES, SCHEMA, State, features, update


def brier(beliefs: dict[str, float], truth: str) -> float:
    if truth not in beliefs:
        raise ValueError("reference hypothesis is outside the candidate set")
    return sum((p - float(h == truth)) ** 2 for h, p in beliefs.items())


def supervision(state: State, truth: str, observation: dict) -> dict:
    action = next(a for a in state.actions if a.id == observation["action_id"])
    prior = brier(state.beliefs, truth)
    posterior = (
        update(state.beliefs, action, observation["outcome"])
        if observation["status"] == "ok"
        else None
    )
    # An unavailable or unexplained observation causes no belief update.
    gain = prior - brier(posterior, truth) if posterior is not None else 0.0
    return {
        "action_id": action.id,
        "features": features(state, action),
        "target_brier_reduction": gain,
        "explained": posterior is not None,
    }


def validate_split(rows: list[dict]) -> None:
    ids, groups = set(), {}
    for row in rows:
        if row["id"] in ids:
            raise ValueError("duplicate case ID")
        ids.add(row["id"])
        split = row["split"]
        if split not in {"train", "check"}:
            raise ValueError("unknown split")
        if row["group"] in groups and groups[row["group"]] != split:
            raise ValueError("a project/fault group crosses splits")
        groups[row["group"]] = split


def train(rows: list[dict], *, alpha: float = 0.01) -> dict:
    """Ridge baseline; numpy is needed only offline. Never learns from check outcomes."""
    import numpy as np

    if not math.isfinite(alpha) or alpha <= 0:
        raise ValueError("alpha must be finite and positive")
    validate_split(rows)
    x, y, ids = [], [], []
    for row in rows:
        if row["split"] != "train":
            continue
        state = State.from_dict(row["public_state"])
        ids.append(row["id"])
        for observation in row["observations"]:
            target = supervision(state, row["reference_hypothesis"], observation)
            x.append(target["features"])
            y.append(target["target_brier_reduction"])
    if not x:
        raise ValueError("no training observations")
    matrix = np.asarray(x, dtype=np.float64)
    weights = np.linalg.solve(matrix.T @ matrix + alpha * np.eye(len(FEATURES)), matrix.T @ y)
    return {
        "schema": SCHEMA,
        "features": list(FEATURES),
        "weights": weights.tolist(),
        "training": {"ids": sorted(ids), "rows": len(y), "alpha": alpha},
        "scope": "Synthetic plumbing baseline; not a validated product model.",
    }
