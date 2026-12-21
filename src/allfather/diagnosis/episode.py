"""Sequential public-state investigation with measured budgets and explicit unresolved stops."""

from __future__ import annotations

import math
import time
from collections.abc import Callable

from allfather.diagnosis.policy import Action, State, select, update


def investigate(
    state: State,
    execute: Callable[[Action, float], dict],
    *,
    budget_seconds: float,
    action_seconds: float = 3,
    max_steps: int = 8,
    policy: str = "gini",
    model: dict | None = None,
    clock: Callable[[], float] = time.perf_counter,
) -> dict:
    """The executor must enforce its passed timeout; this loop cannot preempt a callback.

    No reference cause or future observation is accepted by the selector. A single
    consistent hypothesis is only a property of the prediction table, not a diagnosis.
    """
    if (
        any(not math.isfinite(v) or v <= 0 for v in (budget_seconds, action_seconds))
        or not 1 <= max_steps <= 100
    ):
        raise ValueError("finite positive budgets and 1–100 steps required")
    started = clock()
    history, attempted = [], set()
    current = state
    stop = "step_limit"
    for _ in range(max_steps):
        remaining = budget_seconds - (clock() - started)
        if remaining <= 0:
            stop = "budget_exhausted"
            break
        if sum(p > 0 for p in current.beliefs.values()) == 1:
            stop = "single_consistent_hypothesis"
            break
        available = tuple(a for a in current.actions if a.id not in attempted)
        if not available:
            stop = "actions_exhausted"
            break
        public = State(current.issue, current.beliefs, available)
        action = select(public, policy=policy, model=model, budget_seconds=remaining)
        if action is None:
            stop = "no_affordable_action"
            break
        # Selection overhead is part of the budget too.
        timeout = min(action_seconds, budget_seconds - (clock() - started))
        if timeout <= 0:
            stop = "budget_exhausted"
            break
        attempted.add(action.id)
        tick = clock()
        try:
            observed = execute(action, timeout)
        except (OSError, TimeoutError) as error:
            observed = {"status": "execution_error", "outcome": None, "detail": str(error)}
        elapsed = clock() - tick
        if (
            not isinstance(observed, dict)
            or not isinstance(observed.get("status"), str)
            or (observed["status"] == "ok" and not isinstance(observed.get("outcome"), str))
        ):
            observed = {"status": "invalid_observation", "outcome": None}
        else:
            observed = {
                key: observed[key] for key in ("status", "outcome", "detail") if key in observed
            }
        if elapsed > timeout:
            observed = {**observed, "execution_status": observed["status"], "status": "timeout"}
        before = current.beliefs.copy()
        posterior = (
            update(before, action, observed["outcome"]) if observed["status"] == "ok" else None
        )
        history.append(
            {
                "action_id": action.id,
                "state_before": public.to_dict(),
                "observation": observed,
                "seconds": elapsed,
                "timeout_seconds": timeout,
                "beliefs_after": posterior if posterior is not None else before,
            }
        )
        if observed["status"] == "ok" and posterior is None:
            stop = "needs_new_hypotheses"
            break
        if posterior is not None:
            current = State(current.issue, posterior, current.actions)
        if clock() - started >= budget_seconds:
            stop = "budget_exhausted"
            break
        if sum(p > 0 for p in current.beliefs.values()) == 1:
            stop = "single_consistent_hypothesis"
            break
    return {
        "schema": "diagnostic-episode-v1",
        "stop": stop,
        "steps": history,
        "beliefs": current.beliefs,
        "seconds": clock() - started,
        "budget_seconds": budget_seconds,
        "scope": "Prediction-consistency investigation, not verified diagnosis. Unknown outcomes require new hypotheses; failed/late execution does not eliminate hypotheses.",
        "training_eligible": False,
    }
