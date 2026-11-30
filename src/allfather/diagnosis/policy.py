"""Public-state features and a small JSON policy, with no outcome/label inputs."""

from __future__ import annotations

import math
import re
from dataclasses import asdict, dataclass

SCHEMA = "diagnostic-linear-policy-v1"
FEATURES = (
    "bias",
    "expected_gini_reduction",
    "outcome_fraction",
    "query_overlap",
    "estimated_seconds",
)


@dataclass(frozen=True)
class Action:
    id: str
    description: str
    expected: dict[str, str]
    estimated_seconds: float

    def __post_init__(self):
        if not self.id or not self.expected or not all(self.expected.values()):
            raise ValueError("action requires an ID and nonempty predicted observations")
        if not math.isfinite(self.estimated_seconds) or self.estimated_seconds <= 0:
            raise ValueError("estimated_seconds must be finite and positive")


@dataclass(frozen=True)
class State:
    issue: str
    beliefs: dict[str, float]
    actions: tuple[Action, ...]

    def __post_init__(self):
        if not self.beliefs or any(not math.isfinite(p) or p < 0 for p in self.beliefs.values()):
            raise ValueError("beliefs must be finite nonnegative probabilities")
        if not math.isclose(sum(self.beliefs.values()), 1.0, abs_tol=1e-9):
            raise ValueError("beliefs must sum to one")
        if len({a.id for a in self.actions}) != len(self.actions):
            raise ValueError("duplicate action ID")
        if any(set(a.expected) != set(self.beliefs) for a in self.actions):
            raise ValueError("every action must predict an observation for every hypothesis")

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, value: dict) -> State:
        # An explicit schema prevents accidentally feeding future observations to a policy.
        if set(value) != {"issue", "beliefs", "actions"}:
            raise ValueError("state contains unknown or private fields")
        return cls(value["issue"], value["beliefs"], tuple(Action(**a) for a in value["actions"]))


def update(beliefs: dict[str, float], action: Action, outcome: str) -> dict[str, float] | None:
    """Toy fixed diagnoser: prediction consistency, not proof of a causal explanation.

    None means the prediction set cannot explain the observation. Do not manufacture
    certainty or treat an execution failure as evidence against a hypothesis.
    """
    kept = {h: p if action.expected[h] == outcome else 0.0 for h, p in beliefs.items()}
    total = sum(kept.values())
    return {h: p / total for h, p in kept.items()} if total else None


def features(state: State, action: Action) -> list[float]:
    if action not in state.actions:
        raise ValueError("action is not in the public candidate set")
    masses: dict[str, float] = {}
    for h, p in state.beliefs.items():
        if p:
            masses[action.expected[h]] = masses.get(action.expected[h], 0.0) + p
    prior_gini = 1.0 - sum(p * p for p in state.beliefs.values())
    residual = 0.0
    for outcome, mass in masses.items():
        posterior = update(state.beliefs, action, outcome)
        assert posterior is not None
        residual += mass * (1.0 - sum(p * p for p in posterior.values()))
    query = set(re.findall(r"[a-z0-9]+", state.issue.lower()))
    description = set(re.findall(r"[a-z0-9]+", action.description.lower()))
    return [
        1.0,
        prior_gini - residual,
        len(masses) / len(state.beliefs),
        len(query & description) / max(1, len(query)),
        action.estimated_seconds,
    ]


def validate_model(model: dict) -> None:
    if model.get("schema") != SCHEMA or model.get("features") != list(FEATURES):
        raise ValueError("incompatible policy schema or feature order")
    weights = model.get("weights", [])
    if len(weights) != len(FEATURES) or any(not math.isfinite(w) for w in weights):
        raise ValueError("invalid policy weights")


def predict(model: dict, values: list[float]) -> float:
    validate_model(model)
    if len(values) != len(FEATURES) or any(not math.isfinite(x) for x in values):
        raise ValueError("invalid policy features")
    return sum(w * x for w, x in zip(model["weights"], values, strict=True))


def select(
    state: State,
    *,
    policy: str = "gini",
    model: dict | None = None,
    budget_seconds: float = 1.0,
    cost_weight: float = 0.1,
) -> Action | None:
    """Estimated-cost admission only. The executor must enforce real time limits."""
    if not math.isfinite(budget_seconds) or budget_seconds < 0:
        raise ValueError("budget must be finite and nonnegative")
    if not math.isfinite(cost_weight) or cost_weight < 0:
        raise ValueError("cost weight must be finite and nonnegative")
    if policy not in {"gini", "cheapest", "learned"}:
        raise ValueError("unknown policy")
    if policy == "learned":
        if model is None:
            raise ValueError("learned policy requires a model")
        validate_model(model)
    eligible = [a for a in state.actions if a.estimated_seconds <= budget_seconds]
    if not eligible:
        return None

    def score(action: Action) -> float:
        if policy == "cheapest":
            return -action.estimated_seconds
        values = features(state, action)
        benefit = predict(model, values) if policy == "learned" else values[1]
        return benefit - cost_weight * action.estimated_seconds

    return min(eligible, key=lambda a: (-score(a), a.id))
