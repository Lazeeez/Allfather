"""Descriptive action-pool analysis and explicitly offline prediction-consistency replay.

There are no reference causes or repair labels here. A surviving hypothesis is not
a correct diagnosis, and cached single-run outcomes are not online policy evaluation.
"""

from __future__ import annotations

import hashlib
import math
import random
from collections import Counter
from statistics import median

from allfather.diagnosis.policy import Action, State, select, update

REPLAYABLE = {
    "observed",
    "unexpected_outcome",
    "invalid_observation",
    "execution_failed",
    "setup_failed",
}


def ratio(numerator: int, denominator: int) -> dict:
    return {
        "numerator": numerator,
        "denominator": denominator,
        "value": numerator / denominator if denominator else None,
    }


def latency(values: list[float]) -> dict:
    return {
        "n": len(values),
        "sum_seconds": sum(values),
        "median_seconds": median(values) if values else None,
        "max_seconds": max(values) if values else None,
    }


def consistency(actions: list[dict], observations: dict[str, dict]) -> dict:
    hypotheses = set(actions[0]["action"]["predictions"]) if actions else set()
    survivors = set(hypotheses)
    known, unexpected = [], []
    for item in actions:
        row = observations.get(item["id"])
        if row is None:
            continue
        if row["status"] == "observed":
            known.append(item["action"]["id"])
            survivors &= {
                h
                for h, predicted in item["action"]["predictions"].items()
                if predicted == row["outcome"]
            }
        elif row["status"] == "unexpected_outcome":
            unexpected.append(item["action"]["id"])
    return {
        "known_observation_actions": known,
        "unexpected_observation_actions": unexpected,
        "jointly_consistent_hypotheses": sorted(survivors) if known else None,
        "joint_prediction_conflict": bool(known) and not survivors,
        "scope": "Set intersection under tentative predictions. Unknown observations and failed execution are not converted into eliminations. This is not root-cause correctness.",
    }


def replay(
    items: list[dict],
    observations: dict[str, dict],
    *,
    policy: str,
    budget_seconds: float,
    seed: int = 37,
) -> dict:
    if (
        policy not in {"cheapest", "gini", "random"}
        or not math.isfinite(budget_seconds)
        or budget_seconds <= 0
    ):
        raise ValueError("supported replay policy and finite positive budget required")
    if not items:
        return {"stop": "no_approved_actions", "steps": [], "beliefs": None, "charged_seconds": 0.0}
    hypotheses = sorted(items[0]["action"]["predictions"])
    state = State(
        items[0]["issue"],
        {h: 1 / len(hypotheses) for h in hypotheses},
        tuple(
            Action(
                a["action"]["id"],
                a["action"]["description"],
                a["action"]["predictions"],
                a["action"]["estimated_seconds"],
            )
            for a in items
        ),
    )
    by_id = {a["action"]["id"]: a for a in items}
    rng = random.Random(
        int(hashlib.sha256(f"{seed}:{items[0]['case_id']}".encode()).hexdigest(), 16)
    )
    steps, attempted, charged, stop = [], set(), 0.0, "actions_exhausted"
    while len(attempted) < len(items):
        remaining = budget_seconds - charged
        if remaining <= 0:
            stop = "budget_exhausted"
            break
        if sum(p > 0 for p in state.beliefs.values()) == 1:
            stop = "single_consistent_hypothesis"
            break
        available = tuple(a for a in state.actions if a.id not in attempted)
        public = State(state.issue, state.beliefs, available)
        # The selector sees only public predictions and estimated costs. The recorded
        # outcome and measured cost are looked up after selection, never for admission.
        if policy == "random":
            eligible = sorted(
                (a for a in available if a.estimated_seconds <= remaining), key=lambda a: a.id
            )
            action = rng.choice(eligible) if eligible else None
        else:
            action = select(public, policy=policy, budget_seconds=remaining)
        if action is None:
            stop = "no_affordable_action"
            break
        attempted.add(action.id)
        item = by_id[action.id]
        row = observations.get(item["id"])
        step = {"action_id": action.id, "beliefs_before": state.beliefs.copy()}
        if row is None or row["status"] not in REPLAYABLE:
            steps.append(
                step
                | {
                    "status": "unavailable_observation",
                    "recorded_status": row["status"] if row else "not_recorded",
                    "charged_seconds": 0.0,
                }
            )
            stop = "censored_replay"
            break
        elapsed = row["seconds"]
        if not math.isfinite(elapsed) or elapsed < 0:
            raise ValueError("recorded costs must be finite and nonnegative")
        if elapsed > remaining:
            # A cached result that arrived later cannot be used at this budget.
            charged += min(elapsed, remaining)
            steps.append(
                step
                | {
                    "status": "replay_timeout",
                    "charged_seconds": min(elapsed, remaining),
                    "recorded_seconds": elapsed,
                }
            )
            stop = "budget_exhausted"
            break
        charged += elapsed
        step.update(status=row["status"], charged_seconds=elapsed)
        if row["status"] in {"observed", "unexpected_outcome"}:
            posterior = update(state.beliefs, action, row["outcome"])
            step["outcome"] = row["outcome"]
            if posterior is None:
                steps.append(step | {"beliefs_after": state.beliefs.copy()})
                stop = "needs_new_hypotheses"
                break
            state = State(state.issue, posterior, state.actions)
        step["beliefs_after"] = state.beliefs.copy()
        steps.append(step)
    if stop == "actions_exhausted" and sum(p > 0 for p in state.beliefs.values()) == 1:
        stop = "single_consistent_hypothesis"
    return {"stop": stop, "steps": steps, "beliefs": state.beliefs, "charged_seconds": charged}


def summarize(plan: dict, rows: list[dict], *, budgets: list[float], seed: int = 37) -> dict:
    if (
        not budgets
        or len(budgets) > 12
        or len(set(budgets)) != len(budgets)
        or any(not math.isfinite(b) or b <= 0 for b in budgets)
    ):
        raise ValueError("provide 1–12 distinct positive finite replay budgets")
    observations = {r["id"]: r for r in rows}
    if len(observations) != len(rows) or not set(observations) <= {
        a["id"] for a in plan["actions"]
    }:
        raise ValueError("duplicate or unknown observed action")
    cases = []
    for case in plan["cases"]:
        items = [a for a in plan["actions"] if a["case_id"] == case["id"]]
        approved = [a for a in items if a["review"]["decision"] == "approve"]
        case_rows = [observations[a["id"]] for a in items if a["id"] in observations]
        actual = [r for r in case_rows if "execution" in r]
        usable = [r for r in case_rows if r["status"] in {"observed", "unexpected_outcome"}]
        known = [r for r in usable if r["status"] == "observed"]
        cases.append(
            {
                **case,
                "proposed_actions": len(items),
                "approved_actions": len(approved),
                "recorded_actions": len(case_rows),
                "docker_attempts": len(actual),
                "action_statuses": dict(Counter(r["status"] for r in case_rows)),
                "unrecorded_actions": len(items) - len(case_rows),
                "categorical_outputs_per_docker_attempt": ratio(len(usable), len(actual)),
                "predicted_category_agreement": ratio(len(known), len(usable)),
                "recorded_action_cost": latency([r["seconds"] for r in case_rows]),
                "consistency": consistency(approved, observations),
                "replays": {
                    str(b): {
                        policy: replay(
                            approved, observations, policy=policy, budget_seconds=b, seed=seed
                        )
                        for policy in ("cheapest", "gini", "random")
                    }
                    for b in budgets
                },
            }
        )
    valid = sum(c["teacher_status"] == "ok" for c in cases)
    return {
        "schema": "diagnostic-action-evaluation-v1",
        "seed": seed,
        "replay_budgets_seconds": budgets,
        "cases": cases,
        "teacher_proposal_coverage": ratio(valid, len(cases)),
        "cases_with_approved_actions": ratio(
            sum(c["approved_actions"] > 0 for c in cases), len(cases)
        ),
        "cases_with_docker_attempts": ratio(
            sum(c["docker_attempts"] > 0 for c in cases), len(cases)
        ),
        "joint_prediction_conflict_cases": [
            c["id"] for c in cases if c["consistency"]["joint_prediction_conflict"]
        ],
        "recorded_action_cost": latency([r["seconds"] for r in rows]),
        "diagnosis_accuracy": None,
        "repair_success": None,
        "training_eligible": False,
        "scope": "Descriptive exploratory action coverage and prediction consistency, not diagnosis accuracy, calibration or oracle regret. Denominators retain teacher failures and unrecorded actions. No reference labels are available.",
        "replay_scope": "Offline replay of one recorded observation/cost per fresh-process action. Uniform tentative priors; same approved pool for all policies. Missing observations censor replay; late/failed outputs do not eliminate hypotheses. Policy overhead, latency variability, stateful interactions and online re-execution are not measured. All-action consistency is a post-hoc check and never a selector input.",
    }
