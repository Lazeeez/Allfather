import copy

import pytest

from allfather.diagnosis import evaluation
from allfather.eval.execution import digest, make_plan
from scripts import diagnostic_evaluate as cli
from scripts.diagnostic_proposals import json_bytes


def item(name, predictions, estimate=1):
    return {
        "id": "row-" + name,
        "case_id": "case-one",
        "issue": "fixture issue",
        "repo": "fixture/project",
        "base_commit": "a" * 40,
        "action": {
            "id": name,
            "description": "fixture check",
            "estimated_seconds": estimate,
            "predictions": predictions,
        },
        "review": {"decision": "approve", "script_sha256": "b" * 64},
        "source_sha256": {"main.py": "c" * 64},
    }


def row(action, outcome, seconds=0.5, status="observed"):
    return {
        "id": action["id"],
        "outcome": outcome,
        "seconds": seconds,
        "status": status,
        "execution": {},
    }


@pytest.fixture
def pool():
    return [
        item("cheap", {"h1": "same", "h2": "same", "h3": "same"}, 0.1),
        item("split", {"h1": "left", "h2": "right", "h3": "right"}, 0.5),
    ]


def test_replay_selects_without_access_to_measured_cost_or_future_outcome(pool, monkeypatch):
    rows = {pool[0]["id"]: row(pool[0], "same"), pool[1]["id"]: row(pool[1], "left", 100)}
    original = evaluation.select
    seen = []

    def select(state, **kwargs):
        assert set(vars(state)) == {"issue", "beliefs", "actions"}
        assert all(
            set(vars(a)) == {"id", "description", "expected", "estimated_seconds"}
            for a in state.actions
        )
        seen.append(state)
        return original(state, **kwargs)

    monkeypatch.setattr(evaluation, "select", select)
    result = evaluation.replay(pool, rows, policy="gini", budget_seconds=1)
    assert result["stop"] == "budget_exhausted"
    assert result["steps"][0]["action_id"] == "split"
    assert "outcome" not in result["steps"][0]
    assert result["charged_seconds"] == 1
    assert result["beliefs"] == {"h1": 1 / 3, "h2": 1 / 3, "h3": 1 / 3}
    assert len(seen) == 1


def test_replay_missing_or_late_observation_censors_instead_of_selecting_an_available_one(pool):
    rows = {pool[0]["id"]: row(pool[0], "same")}
    assert (
        evaluation.replay(pool, rows, policy="gini", budget_seconds=2)["stop"] == "censored_replay"
    )
    rows[pool[1]["id"]] = row(pool[1], "left", status="budget_exceeded")
    result = evaluation.replay(pool, rows, policy="gini", budget_seconds=100)
    assert result["stop"] == "censored_replay" and result["charged_seconds"] == 0


def test_replay_failed_execution_and_unexpected_outcome_do_not_eliminate_hypotheses(pool):
    rows = {
        pool[0]["id"]: row(pool[0], None, status="execution_failed"),
        pool[1]["id"]: row(pool[1], "unknown", status="unexpected_outcome"),
    }
    result = evaluation.replay(pool, rows, policy="cheapest", budget_seconds=2)
    assert result["stop"] == "needs_new_hypotheses"
    assert len(result["steps"]) == 2 and result["charged_seconds"] == 1
    assert all(p == 1 / 3 for p in result["beliefs"].values())


def test_consistency_conflict_is_distinct_from_replay_early_stop():
    items = [
        item("first", {"h1": "yes", "h2": "no"}, 0.1),
        item("second", {"h1": "yes", "h2": "no"}, 0.2),
    ]
    rows = {items[0]["id"]: row(items[0], "yes"), items[1]["id"]: row(items[1], "no")}
    assert (
        evaluation.replay(items, rows, policy="cheapest", budget_seconds=2)["stop"]
        == "single_consistent_hypothesis"
    )
    analysis = evaluation.consistency(items, rows)
    assert analysis["joint_prediction_conflict"]
    assert analysis["jointly_consistent_hypotheses"] == []


def test_random_replay_is_seeded_and_input_order_invariant(pool):
    rows = {pool[0]["id"]: row(pool[0], "same"), pool[1]["id"]: row(pool[1], "left")}
    assert evaluation.replay(pool, rows, policy="random", budget_seconds=2) == evaluation.replay(
        list(reversed(pool)), rows, policy="random", budget_seconds=2
    )


def test_empty_denominators_and_teacher_failures_are_preserved():
    plan = {
        "cases": [
            {"id": "failed", "teacher_status": "invalid_proposal"},
            {"id": "missing", "teacher_status": "not_recorded"},
        ],
        "actions": [],
    }
    report = evaluation.summarize(plan, [], budgets=[1, 5])
    assert report["teacher_proposal_coverage"] == {"numerator": 0, "denominator": 2, "value": 0}
    assert report["diagnosis_accuracy"] is None and report["repair_success"] is None
    assert report["cases"][0]["predicted_category_agreement"]["value"] is None
    assert report["cases"][0]["consistency"]["jointly_consistent_hypotheses"] is None
    assert report["cases"][0]["replays"]["1"]["gini"]["stop"] == "no_approved_actions"


@pytest.fixture
def collection(tmp_path):
    action = item("one", {"h1": "yes", "h2": "no"})
    plan = {
        "cases": [{"id": "case-one", "teacher_status": "ok"}],
        "actions": [action],
        "review_counts": {"approve": 1},
    }
    raw = json_bytes(plan) + b"\n"
    (tmp_path / "action-plan.json").write_bytes(raw)
    image = {"image_id": "sha256:" + "d" * 64, "endpoint": "unix:///fixture/docker.sock"}
    recipe = {
        "schema": "diagnostic-reviewed-action-run-v1",
        "plan_sha256": digest(raw),
        "docker": image,
        "budget_seconds": 300,
    }
    manifest = make_plan(
        [action["id"]],
        {
            action["id"]: {
                "repo": action["repo"],
                "base_commit": action["base_commit"],
                "text": action["issue"],
            }
        },
        recipe,
        37,
    )
    manifest_bytes = json_bytes(manifest)
    (tmp_path / "observations.execution.json").write_bytes(manifest_bytes)
    observation = {
        **row(action, "yes", seconds=1),
        "case_id": "case-one",
        "action_id": "one",
        "decision": "approve",
        "training_eligible": False,
        "execution_manifest_sha256": digest(manifest_bytes),
        "execution": {
            "script_sha256": "b" * 64,
            "image_id": image["image_id"],
            "total_seconds": 0.8,
            "snapshot": {"commit": "a" * 40, "files": [{"path": "main.py", "sha256": "c" * 64}]},
            "limits": {
                "process_seconds": 20,
                "max_output_bytes": 16384,
                "memory_mb": 512,
                "cpus": 1,
                "pids": 64,
                "network": "none",
            },
            "status": "ok",
            "returncode": 0,
            "truncated": False,
            "cleanup": {"status": "ok"},
            "output": '{"observation":"yes"}',
        },
    }
    (tmp_path / "observations.jsonl").write_bytes(json_bytes(observation) + b"\n")
    return tmp_path, plan, observation


def test_collection_verification_and_missing_invocation_records(collection):
    path, plan, observation = collection
    rows, provenance = cli.verify_collection(path, plan)
    assert rows == [observation]
    assert provenance["state"] == "recorded"
    assert provenance["missing_invocation_records"] and provenance["missing_summary"]
    assert provenance["setup_seconds"] is None and provenance["collection_seconds"] is None
    (path / "observations.jsonl").unlink()
    rows, provenance = cli.verify_collection(path, plan)
    assert not rows and provenance["state"] == "partial"


@pytest.mark.parametrize(
    "mutation",
    [
        "plan",
        "script",
        "snapshot",
        "image",
        "limits",
        "timing",
        "stdout",
        "status",
        "approval",
        "duplicate",
        "summary",
    ],
)
def test_collection_verification_rejects_changed_evidence(collection, mutation):
    path, plan, original = collection
    observation = copy.deepcopy(original)
    if mutation == "plan":
        plan["review_counts"]["approve"] = 0
    elif mutation == "script":
        observation["execution"]["script_sha256"] = "wrong"
    elif mutation == "snapshot":
        observation["execution"]["snapshot"]["commit"] = "wrong"
    elif mutation == "image":
        observation["execution"]["image_id"] = "wrong"
    elif mutation == "limits":
        observation["execution"]["limits"]["network"] = "host"
    elif mutation == "timing":
        observation["seconds"] = 0.1
    elif mutation == "stdout":
        observation["execution"]["output"] = '{"observation":"no"}'
    elif mutation == "status":
        observation["status"] = "unexpected_outcome"
    elif mutation == "approval":
        observation["decision"] = "reject"
    elif mutation == "summary":
        (path / "summary.json").write_bytes(b"{}")
    raw = json_bytes(observation) + b"\n"
    (path / "observations.jsonl").write_bytes(raw + raw if mutation == "duplicate" else raw)
    with pytest.raises(ValueError):
        cli.verify_collection(path, plan)
