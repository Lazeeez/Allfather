import copy
import json
import subprocess
from pathlib import Path

import pytest

from allfather.diagnosis import fixture
from allfather.diagnosis.learning import supervision, train, validate_split
from allfather.diagnosis.policy import Action, State, features, predict, select, update
from scripts import diagnostic_pilot as pilot


def test_prediction_partitions_distinguish_causes_without_future_outcomes():
    state = fixture.state("light", "dark")
    raw, loaded, _, cache = state.actions
    assert features(state, raw)[1] == pytest.approx(0)
    assert features(state, loaded)[1] > 0
    assert update(state.beliefs, loaded, "light") == {"loader": 1.0, "adapter": 0.0, "cache": 0.0}
    assert update(state.beliefs, cache, "unpredicted") is None
    assert select(state, budget_seconds=0) is None
    assert select(state, policy="cheapest").id == "raw"
    assert select(state, policy="gini").id == "cache"
    assert select(state, policy="gini", budget_seconds=0.015).id == "raw"
    with pytest.raises(ValueError, match="private"):
        State.from_dict(state.to_dict() | {"reference_hypothesis": "cache"})


@pytest.mark.parametrize("value", [-1, float("nan"), float("inf")])
def test_invalid_costs_and_budgets_are_rejected(value):
    state = fixture.state("a", "b")
    with pytest.raises(ValueError):
        select(state, budget_seconds=value)
    with pytest.raises(ValueError):
        Action("probe", "description", {"a": "yes"}, value)


def test_duplicate_actions_and_incomplete_predictions_are_rejected():
    state = fixture.state("a", "b")
    with pytest.raises(ValueError, match="duplicate"):
        State(state.issue, state.beliefs, (state.actions[0], state.actions[0]))
    with pytest.raises(ValueError, match="every hypothesis"):
        State(state.issue, state.beliefs, (Action("x", "x", {"loader": "a"}, 1),))


def test_execution_failure_does_not_eliminate_hypotheses():
    state = fixture.state("a", "b")
    for status in ("error", "timeout", "budget_exhausted"):
        target = supervision(
            state, "loader", {"action_id": "loaded", "status": status, "outcome": "a"}
        )
        assert target["target_brier_reduction"] == 0
        assert not target["explained"]
    unexplained = supervision(
        state, "loader", {"action_id": "loaded", "status": "ok", "outcome": "unexpected"}
    )
    assert not unexplained["explained"]


def test_fixture_timeout_is_an_execution_status(monkeypatch):
    def timeout(*args, **kwargs):
        raise subprocess.TimeoutExpired(args[0], kwargs["timeout"])

    monkeypatch.setattr(fixture.subprocess, "run", timeout)
    row = fixture.execute("cache", "a", "b", "loaded", 0.1)
    assert row["status"] == "timeout"
    assert row["outcome"] is None
    assert row["seconds"] >= 0


def test_process_launch_failure_is_recorded(monkeypatch):
    def failed(*args, **kwargs):
        raise OSError("process unavailable")

    monkeypatch.setattr(fixture.subprocess, "run", failed)
    row = fixture.execute("cache", "a", "b", "loaded", 1)
    assert row["status"] == "error"
    assert row["outcome"] is None
    assert "process unavailable" in row["detail"]


def test_collection_budget_exhaustion_prevents_process_launch(monkeypatch):
    ticks = iter([0.0, 2.0, 3.0, 4.0])
    monkeypatch.setattr(pilot.time, "perf_counter", lambda: next(ticks))

    def forbidden(*args, **kwargs):
        raise AssertionError("exhausted budget must not execute")

    monkeypatch.setattr(fixture, "execute", forbidden)
    row = pilot.collect(
        pilot.load_cases(pilot.DEFAULT_MANIFEST)[0], seed=37, case_seconds=1, action_seconds=1
    )
    assert row["status"] == "invalid_fixture"
    assert not row["observations"]
    assert all(c["status"] == "budget_exhausted" for c in row["controls"])


def test_plan_only_and_complete_pipeline_resume_and_label_boundary(tmp_path, monkeypatch):
    out = tmp_path / "pilot"
    args = ["--out", str(out)]
    original = fixture.execute

    def forbidden(*args, **kwargs):
        raise AssertionError("plan/resume must not execute any probes")

    monkeypatch.setattr(fixture, "execute", forbidden)
    assert pilot.main([*args, "--plan-only"]) == 0
    assert not (out / "observations.jsonl").exists()
    monkeypatch.setattr(fixture, "execute", original)
    assert pilot.main(args) == 0
    target = out / "observations.jsonl"
    captured = target.read_bytes()
    rows = [json.loads(line) for line in captured.splitlines()]
    assert len(rows) == 6
    assert all(r["status"] == "complete" for r in rows)
    assert all(len(r["observations"]) == 4 for r in rows)
    for row in rows:
        assert row["controls"][0]["outcome"] != row["controls"][1]["outcome"]
    # The issue and public hypotheses are identical across causes in a matched group.
    for group in {r["group"] for r in rows}:
        states = [r["public_state"] for r in rows if r["group"] == group]
        assert all(s == states[0] for s in states)
    model = train(rows)
    changed = copy.deepcopy(rows)
    for row in changed:
        if row["split"] == "check":
            row["reference_hypothesis"] = object()
            row["observations"] = object()
            row["public_state"] = object()
    assert train(changed) == model  # not even readable check inputs may affect training
    monkeypatch.setattr(fixture, "execute", forbidden)
    assert pilot.main(args) == 0
    assert target.read_bytes() == captured
    with pytest.raises(ValueError, match="changed"):
        pilot.main([*args, "--seed", "38"])
    report = json.loads((out / "report.json").read_bytes())
    assert report["complete_check_cases"] == 3
    assert report["policies"]["cheapest"]["mean_brier_reduction"] == pytest.approx(0)
    assert report["policies"]["gini"]["mean_brier_reduction"] > 0
    assert all(d["oracle_regret"] >= -1e-12 for d in report["decisions"])


def test_project_groups_cannot_cross_splits():
    rows = [
        {"id": "a", "group": "same-project", "split": "train"},
        {"id": "b", "group": "same-project", "split": "check"},
    ]
    with pytest.raises(ValueError, match="crosses"):
        validate_split(rows)


def test_python_browser_policy_contract():
    contract = json.loads(
        (Path(__file__).parents[1] / "web/test/diagnostic-policy.json").read_bytes()
    )
    for case in contract["cases"]:
        assert predict(contract["model"], case["features"]) == pytest.approx(case["expected"])
    with pytest.raises(ValueError, match="feature order"):
        predict(
            contract["model"] | {"features": list(reversed(contract["model"]["features"]))}, [0] * 5
        )
