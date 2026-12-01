"""Review binding and bounded-execution routing; fixture text is never run on host."""

import copy
import json

import pytest

from allfather.eval.execution import digest
from scripts import diagnostic_actions as actions
from scripts.diagnostic_proposals import json_bytes
from scripts.diagnostic_review import review_template

SOURCE = b"# inert source fixture\n"


@pytest.fixture
def report():
    context = {
        "repo": "fixture/project",
        "base_commit": "a" * 40,
        "issue": "fixture report",
        "observations": [
            {"status": "ok", "evidence": {"path": "main.py", "sha256": digest(SOURCE)}}
        ],
    }
    task = {"id": "case-one", "context": context, "context_sha256": digest(json_bytes(context))}
    response = {
        "id": "case-one",
        "context_sha256": task["context_sha256"],
        "teacher": {"model": "fixture", "revision": "a" * 40},
        "hypotheses": [
            {"id": "h1", "claim": "first", "evidence_ids": []},
            {"id": "h2", "claim": "second", "evidence_ids": []},
        ],
        "actions": [
            {
                "id": name,
                "description": "fixture check",
                "source_paths": ["main.py"],
                "script": "raise AssertionError('must not run on host')",
                "estimated_seconds": 1,
                "predictions": {"h1": "yes", "h2": "no"},
            }
            for name in ("a1", "a2")
        ],
    }
    return {
        "package_sha256": "b" * 64,
        "execution_manifest_sha256": "c" * 64,
        "artifact_sha256": {"generations.jsonl": "d" * 64},
        "cases": [
            {"id": "case-one", "status": "ok", "task": task, "generation": {"response": response}},
            {"id": "case-two", "status": "not_recorded", "generation": None},
        ],
    }


def decide(report, decision="approve"):
    rows = review_template(report)
    rows[0].update(
        decision=decision,
        reviewer="fixture reviewer",
        reviewer_kind="assistant",
        rationale="fixture-only review",
    )
    return rows


def test_decisions_keep_all_cases_and_bind_every_action(report):
    plan = actions.prepare(report, decide(report))
    assert len(plan["cases"]) == 2 and len(plan["actions"]) == 2
    assert plan["review_counts"] == {"approve": 1, "pending": 1}
    assert not plan["training_eligible"]
    assert plan["actions"][0]["source_sha256"] == {"main.py": digest(SOURCE)}
    assert plan["actions"][0]["review"]["reviewer_kind"] == "assistant"


@pytest.mark.parametrize(
    "change",
    [
        "missing",
        "duplicate",
        "unknown",
        "context",
        "script",
        "response",
        "reviewer",
        "kind",
        "rationale",
        "decision",
        "extra",
    ],
)
def test_decisions_reject_stale_missing_or_unattributed_reviews(report, change):
    rows = decide(report)
    if change == "missing":
        rows.pop()
    elif change == "duplicate":
        rows.append(copy.deepcopy(rows[0]))
    elif change == "unknown":
        rows[0]["action_id"] = "unknown"
    elif change in {"context", "script", "response"}:
        rows[0][change + "_sha256"] = "wrong"
    elif change == "reviewer":
        rows[0]["reviewer"] = " "
    elif change == "kind":
        rows[0]["reviewer_kind"] = "unspecified"
    elif change == "rationale":
        rows[0]["rationale"] = ""
    elif change == "decision":
        rows[0]["decision"] = "auto-approved"
    else:
        rows[0]["training_eligible"] = True
    with pytest.raises(ValueError):
        actions.prepare(report, rows)


@pytest.mark.parametrize("decision", ["pending", "reject", "defer"])
def test_unapproved_actions_never_touch_snapshot_or_docker(report, monkeypatch, tmp_path, decision):
    rows = review_template(report) if decision == "pending" else decide(report, decision)
    item = actions.prepare(report, rows)["actions"][0]
    monkeypatch.setattr(actions, "Snapshot", lambda *a: pytest.fail("snapshot accessed"))
    monkeypatch.setattr(actions.docker_runner, "execute", lambda *a, **k: pytest.fail("executed"))
    result = actions.collect(item, tmp_path, None, seconds=10)
    assert result["status"] == "not_approved" and result["seconds"] == 0


def install_runner(monkeypatch, *, source=SOURCE, output='{"observation":"yes"}', status="ok"):
    calls = []

    class Snapshot:
        def __init__(self, mirror, commit):
            assert commit == "a" * 40

        def read(self, path):
            assert path == "main.py"
            return source

    def execute(snapshot, paths, script, image, **kwargs):
        calls.append((paths, script, image, kwargs))
        return {"status": status, "output": output, "observation": None}

    monkeypatch.setattr(actions, "Snapshot", Snapshot)
    monkeypatch.setattr(actions.docker_runner, "execute", execute)
    return calls


@pytest.mark.parametrize(
    "output,expected",
    [
        ('{"observation":"yes"}', "observed"),
        ('{"observation":"other"}', "unexpected_outcome"),
        ('{"observation":{}}', "invalid_observation"),
        ('{"observation":""}', "invalid_observation"),
        ('{"observation":"yes","extra":true}', "invalid_observation"),
        ('{"observation":"yes","observation":"no"}', "invalid_observation"),
        ('{"observation":NaN}', "invalid_observation"),
    ],
)
def test_collect_categorical_contract_and_unknown_outcomes(
    report, monkeypatch, tmp_path, output, expected
):
    item = actions.prepare(report, decide(report))["actions"][0]
    calls = install_runner(monkeypatch, output=output)
    result = actions.collect(item, tmp_path, {"image_id": "pinned-image"}, seconds=60)
    assert result["status"] == expected and not result["training_eligible"]
    assert len(calls) == 1 and calls[0][3]["seconds"] == 20
    assert calls[0][0] == ["main.py"]
    assert calls[0][1] == item["action"]["script"].encode()


@pytest.mark.parametrize(
    "failure", ["source", "script", "budget", "setup_budget", "late", "execution"]
)
def test_collect_fails_closed_on_identity_and_budget_errors(report, monkeypatch, tmp_path, failure):
    item = actions.prepare(report, decide(report))["actions"][0]
    calls = install_runner(
        monkeypatch,
        source=b"changed" if failure == "source" else SOURCE,
        status="timeout" if failure == "execution" else "ok",
    )
    if failure == "script":
        item["action"]["script"] = "changed"
    kwargs = {}
    if failure == "setup_budget":
        ticks = iter([0, 2, 2])
        kwargs["clock"] = lambda: next(ticks)
    elif failure == "late":
        ticks = iter([0, 0, 2, 2])
        kwargs["clock"] = lambda: next(ticks)
    result = actions.collect(
        item,
        tmp_path,
        {"image_id": "pinned-image"},
        seconds=0 if failure == "budget" else 1,
        **kwargs,
    )
    expected = {
        "source": "setup_failed",
        "script": "setup_failed",
        "budget": "budget_exhausted",
        "setup_budget": "budget_exhausted",
        "late": "budget_exceeded",
        "execution": "execution_failed",
    }
    assert result["status"] == expected[failure]
    assert "outcome" not in result
    assert bool(calls) == (failure in {"late", "execution"})


def test_main_plan_then_collect_resume_and_stale_decisions(report, monkeypatch, tmp_path):
    monkeypatch.setattr(actions, "read_report", lambda *a, **k: report)
    rows = decide(report)
    review_file = tmp_path / "reviews.jsonl"
    review_file.write_bytes(b"".join(json_bytes(r) + b"\n" for r in rows))
    args = [
        "--package",
        str(tmp_path),
        "--run",
        str(tmp_path),
        "--reviews",
        str(review_file),
        "--out",
        str(tmp_path / "out"),
    ]
    monkeypatch.setattr(
        actions.docker_runner,
        "resolve_image",
        lambda *a: pytest.fail("plan must not inspect Docker"),
    )
    assert actions.main(args) == 0
    calls = install_runner(monkeypatch)
    monkeypatch.setattr(
        actions.docker_runner, "resolve_image", lambda *a: {"image_id": "pinned-image"}
    )
    assert actions.main(args + ["--execute-approved"]) == 0
    assert len(calls) == 1
    assert actions.main(args + ["--execute-approved"]) == 0
    assert len(calls) == 1
    summary = json.loads((tmp_path / "out/summary.json").read_bytes())
    assert len(summary["cases"]) == 2
    assert summary["action_statuses"] == {"observed": 1, "not_approved": 1}
    assert len(list((tmp_path / "out").glob("invocation-*.json"))) == 2
    rows[0]["decision"] = "reject"
    review_file.write_bytes(b"".join(json_bytes(r) + b"\n" for r in rows))
    with pytest.raises(ValueError, match="plan changed"):
        actions.main(args + ["--execute-approved"])


@pytest.mark.parametrize("has_actions", [True, False])
def test_no_approvals_need_no_docker_or_source(report, monkeypatch, tmp_path, has_actions):
    if not has_actions:
        report["cases"] = [report["cases"][1]]
    monkeypatch.setattr(actions, "read_report", lambda *a, **k: report)
    monkeypatch.setattr(
        actions.docker_runner, "resolve_image", lambda *a: pytest.fail("Docker accessed")
    )
    monkeypatch.setattr(actions, "Snapshot", lambda *a: pytest.fail("source accessed"))
    path = tmp_path / "reviews.jsonl"
    path.write_bytes(b"".join(json_bytes(r) + b"\n" for r in review_template(report)))
    assert (
        actions.main(
            [
                "--package",
                str(tmp_path),
                "--run",
                str(tmp_path),
                "--reviews",
                str(path),
                "--out",
                str(tmp_path / "out"),
                "--execute-approved",
            ]
        )
        == 0
    )


@pytest.mark.parametrize(
    "raw", [b'{"decision":"reject","decision":"approve"}\n', b'{"decision":NaN}\n']
)
def test_reviews_reject_ambiguous_json(raw):
    with pytest.raises(ValueError):
        actions.decisions(raw)
