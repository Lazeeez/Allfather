import copy
import json
from contextlib import nullcontext
from types import SimpleNamespace

import pytest

from allfather.diagnosis import fixture
from allfather.diagnosis.episode import investigate
from allfather.diagnosis.snapshot import Snapshot, SnapshotError
from allfather.diagnosis.source_actions import observe, propose
from scripts import diagnostic_context, diagnostic_proposals, diagnostic_teacher


class MemorySnapshot:
    commit = "a" * 40
    tree = "b" * 40
    excerpt = Snapshot.excerpt

    def __init__(self, files):
        self.files = files
        self.entries = {p: {"mode": "100644", "oid": "b" * 40} for p in files}

    def read(self, path):
        if path not in self.files:
            raise SnapshotError("absent")
        return self.files[path].encode()


def test_source_windows_follow_report_lines_names_and_quoted_code():
    source = "# padding\n" * 150 + "def diagnose():\n    return 7\n"
    snapshot = MemorySnapshot({"pkg/a.py": source})
    report = "At https://github.com/example/project/blob/main/pkg/a.py#L151, diagnose fails.\n```python\n    return 7\n```"
    plan = propose(snapshot, report, ["pkg/a.py"])
    assert plan["planning_source_bytes"] == len(source.encode())
    assert not plan["failures"]
    assert plan["actions"][0]["start_line"] > 100
    assert len({a["id"] for a in plan["actions"]}) == len(plan["actions"])
    observations = [observe(snapshot, action) for action in plan["actions"]]
    assert all(o["status"] == "ok" for o in observations)
    assert "def diagnose" in observations[0]["evidence"]["text"]
    assert observations[0]["evidence"]["start_line"] == plan["actions"][0]["start_line"]
    assert observations[0]["evidence"]["truncated"]
    with pytest.raises(SnapshotError, match="outside"):
        snapshot.excerpt("pkg/a.py", start_line=9000)
    with pytest.raises(ValueError):
        observe(snapshot, plan["actions"][0] | {"max_lines": 10000})


def test_planning_keeps_invalid_syntax_missing_files_and_out_of_range_anchors_visible():
    snapshot = MemorySnapshot({"bad.py": "def broken(:\n"})
    plan = propose(snapshot, 'File "bad.py", line 999', ["bad.py", "missing.py"])
    assert {e["status"] for e in plan["failures"]} == {
        "structure_unavailable",
        "source_unavailable",
        "report_line_out_of_range",
    }
    assert len(plan["actions"]) == 1
    assert observe(snapshot, plan["actions"][0])["status"] == "ok"


def test_source_planner_does_not_confuse_module_paths_with_constructor_mentions():
    constructors = "\n".join(
        f"class C{i}:\n    def __init__(self): pass\n" + "# padding\n" * 70 for i in range(10)
    )
    source = (
        constructors
        + '_FAST_TASKS = {"title"}\n'
        + "# padding\n" * 70
        + 'if task in _FAST_TASKS:\n    model = "fast"\n'
    )
    snapshot = MemorySnapshot({"router.py": source})
    plan = propose(
        snapshot,
        "router.py uses `_FAST_TASKS`; plugin/providers/__init__.py supplies a default.",
        ["router.py"],
        limit=3,
    )
    assert not any(a["reason"] == "report names __init__" for a in plan["actions"])
    evidence = "\n".join(observe(snapshot, a)["evidence"]["text"] for a in plan["actions"])
    assert '_FAST_TASKS = {"title"}' in evidence and "if task in _FAST_TASKS:" in evidence
    explicit = propose(snapshot, "The __init__ method fails in router.py", ["router.py"], limit=1)
    assert explicit["actions"][0]["reason"] == "report names __init__"


def test_source_planner_spends_windows_on_uncovered_report_anchors():
    source = (
        "def first():\n    pass\ndef second():\n    pass\n"
        + "# padding\n" * 100
        + "def distant():\n    pass\n"
    )
    snapshot = MemorySnapshot({"code.py": source})
    plan = propose(snapshot, "first second distant in code.py", ["code.py"], limit=2)
    evidence = "\n".join(observe(snapshot, a)["evidence"]["text"] for a in plan["actions"])
    assert len(plan["actions"]) == 2
    assert "def first" in evidence and "def second" in evidence and "def distant" in evidence


def test_source_planner_does_not_treat_character_truncation_as_visible_evidence():
    source = (
        "def first(): pass\n"
        + "# padding\n" * 35
        + "#"
        + "x" * 7000
        + "\n"
        + "# padding\n" * 3
        + "def distant(): pass\n"
    )
    snapshot = MemorySnapshot({"code.py": source})
    plan = propose(snapshot, "first and distant in code.py", ["code.py"], limit=2)
    assert len(plan["actions"]) == 2
    evidence = [observe(snapshot, a)["evidence"]["text"] for a in plan["actions"]]
    assert "def distant" not in evidence[0]
    assert "def distant" in evidence[1]
    assert all(len(text) <= 6000 for text in evidence)


def test_source_planner_retains_empty_file_overviews():
    snapshot = MemorySnapshot({"empty.py": ""})
    plan = propose(snapshot, "empty.py", ["empty.py"])
    assert len(plan["actions"]) == 1 and not plan["failures"]
    assert observe(snapshot, plan["actions"][0])["evidence"]["text"] == ""


def test_source_planner_finds_distinctive_attribute_references_without_matching_generic_prose():
    snapshot = MemorySnapshot(
        {"code.py": "# padding\n" * 100 + "value = profile.default_aux_model\nmodel = value\n"}
    )
    plan = propose(snapshot, "The model uses default_aux_model in code.py", ["code.py"], limit=1)
    assert plan["actions"][0]["reason"] == "report identifier default_aux_model"
    assert "profile.default_aux_model" in observe(snapshot, plan["actions"][0])["evidence"]["text"]


def test_public_context_does_not_read_private_probe_fields(monkeypatch, tmp_path):
    snapshot = MemorySnapshot({"main.py": "def load():\n    return 1\n"})
    monkeypatch.setattr(diagnostic_context, "Snapshot", lambda *a: snapshot)
    case = {
        "id": "case",
        "repo": "example/project",
        "base_commit": snapshot.commit,
        "text": "main.py load returns the wrong value",
        "probes": object(),
        "gold_files": object(),
    }
    row = diagnostic_context.collect(case, tmp_path)
    assert row["status"] == "collected"
    assert "probes" not in row and "gold_files" not in row
    json.dumps(row, allow_nan=False)


def test_sequential_state_updates_use_only_completed_observations():
    state = fixture.state("old", "new")
    now, calls = [0.0], []

    def execute(action, timeout):
        calls.append((action.id, timeout))
        now[0] += 0.4
        return {
            "status": "ok",
            "outcome": action.expected["loader"],
            "reference_hypothesis": object(),
        }

    result = investigate(state, execute, budget_seconds=1, action_seconds=0.6, clock=lambda: now[0])
    assert result["stop"] == "single_consistent_hypothesis"
    assert [c[0] for c in calls] == ["cache", "loaded"]
    assert result["beliefs"]["loader"] == 1
    assert result["steps"][0]["state_before"]["beliefs"] == state.beliefs
    assert result["steps"][1]["state_before"]["beliefs"] == {
        "loader": 0.5,
        "adapter": 0.5,
        "cache": 0,
    }
    assert result["seconds"] == pytest.approx(0.8)
    json.dumps(result, allow_nan=False)  # callback's private extra never enters the trace


def test_unknown_observation_stops_for_new_hypotheses_without_false_certainty():
    state = fixture.state("old", "new")
    result = investigate(
        state, lambda *a: {"status": "ok", "outcome": "unpredicted"}, budget_seconds=1
    )
    assert result["stop"] == "needs_new_hypotheses"
    assert len(result["steps"]) == 1
    assert result["beliefs"] == state.beliefs


def test_execution_errors_and_late_results_do_not_eliminate_hypotheses():
    state = fixture.state("old", "new")
    result = investigate(state, lambda *a: {"status": "error", "outcome": "old"}, budget_seconds=1)
    assert result["stop"] == "actions_exhausted"
    assert len({s["action_id"] for s in result["steps"]}) == 4
    assert result["beliefs"] == state.beliefs
    now = [0.0]

    def slow(action, timeout):
        now[0] += 0.6
        return {"status": "ok", "outcome": action.expected["loader"]}

    late = investigate(state, slow, budget_seconds=0.5, clock=lambda: now[0])
    assert late["stop"] == "budget_exhausted"
    assert late["steps"][0]["observation"]["status"] == "timeout"
    assert late["beliefs"] == state.beliefs


def test_no_affordable_action_or_invalid_observation_never_becomes_diagnosis():
    state = fixture.state("old", "new")
    result = investigate(state, lambda *a: pytest.fail("should not execute"), budget_seconds=0.001)
    assert result["stop"] == "no_affordable_action"
    result = investigate(state, lambda *a: None, budget_seconds=1, max_steps=2)
    assert result["stop"] == "step_limit"
    assert all(s["observation"]["status"] == "invalid_observation" for s in result["steps"])
    assert result["beliefs"] == state.beliefs


@pytest.fixture
def task():
    snapshot = MemorySnapshot({"main.py": "def load():\n    return 1\n"})
    plan = propose(snapshot, "main.py load fails", ["main.py"])
    row = {
        "schema": "diagnostic-public-context-v1",
        "status": "collected",
        "id": "case",
        "repo": "example/project",
        "base_commit": snapshot.commit,
        "tree": snapshot.tree,
        "issue": "load fails",
        "plan": plan,
        "observations": [observe(snapshot, a) for a in plan["actions"]],
        "reference_hypothesis": object(),
    }
    row["observations"][0]["private_label"] = object()
    row["observations"][0]["evidence"]["future_outcome"] = object()
    return diagnostic_proposals.requests([row])[0]


def response(task):
    return {
        "id": task["id"],
        "context_sha256": task["context_sha256"],
        "teacher": {"model": "fixture/model", "revision": "a" * 40},
        "hypotheses": [
            {"id": "h1", "claim": "wrong input", "evidence_ids": []},
            {"id": "h2", "claim": "wrong transform", "evidence_ids": []},
        ],
        "actions": [
            {
                "id": f"a{i}",
                "description": "inspect input",
                "source_paths": ["main.py"],
                "script": "raise AssertionError('ingestion must never execute this')",
                "estimated_seconds": 1,
                "predictions": {"h1": "bad", "h2": "good"},
            }
            for i in range(2)
        ],
    }


def test_teacher_requests_project_public_fields_and_ingestion_does_not_execute(task):
    assert "reference_hypothesis" not in json.dumps(task)
    assert "future_outcome" not in json.dumps(task)
    result = diagnostic_proposals.validate_response(task, response(task))
    assert result["review_status"] == "unreviewed"
    assert not result["training_eligible"]
    assert all(s["review_status"] == "unreviewed" for s in result["scripts"])
    assert result["public_state"]["beliefs"] == {"h1": 0.5, "h2": 0.5}


@pytest.mark.parametrize(
    "failure",
    [
        "private_field",
        "stale_context",
        "mutable_model",
        "missing_prediction",
        "unknown_evidence",
        "undeclared_file",
        "invalid_python",
        "infinite_cost",
        "duplicate_action",
    ],
)
def test_invalid_teacher_responses_are_rejected(task, failure):
    row = response(task)
    if failure == "private_field":
        row["reference_hypothesis"] = "h1"
    elif failure == "stale_context":
        row["context_sha256"] = "b" * 64
    elif failure == "mutable_model":
        row["teacher"]["revision"] = "main"
    elif failure == "missing_prediction":
        row["actions"][0]["predictions"].pop("h2")
    elif failure == "unknown_evidence":
        row["hypotheses"][0]["evidence_ids"] = ["not-shown"]
    elif failure == "undeclared_file":
        row["actions"][0]["source_paths"] = ["../private"]
    elif failure == "invalid_python":
        row["actions"][0]["script"] = "def broken(:"
    elif failure == "infinite_cost":
        row["actions"][0]["estimated_seconds"] = float("inf")
    else:
        row["actions"][1] = copy.deepcopy(row["actions"][0])
    with pytest.raises(ValueError):
        diagnostic_proposals.validate_response(task, row)


def test_response_batch_requires_complete_coverage_before_writing(task, tmp_path):
    tasks, responses, out = (
        tmp_path / name for name in ("tasks.jsonl", "responses.jsonl", "out.jsonl")
    )
    tasks.write_text(json.dumps(task) + "\n", encoding="utf-8")
    responses.write_text(json.dumps(response(task) | {"id": "other"}) + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="every task"):
        diagnostic_proposals.main(
            ["ingest", "--tasks", str(tasks), "--responses", str(responses), "--out", str(out)]
        )
    assert not out.exists()


def test_teacher_assets_are_local_and_content_addressed(tmp_path):
    for name in ("config.json", "tokenizer_config.json"):
        (tmp_path / name).write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError, match="safetensors"):
        diagnostic_teacher.assets(tmp_path)
    weights = tmp_path / "model.safetensors"
    weights.write_bytes(b"test fixture, not real weights")
    before = diagnostic_teacher.assets(tmp_path)
    cache = tmp_path / ".cache/huggingface/trees"
    cache.mkdir(parents=True)
    (cache / "fixture.json").write_text('{"local_cache_metadata":1}', encoding="utf-8")
    assert diagnostic_teacher.assets(tmp_path) == before
    weights.write_bytes(b"changed fixture weights")
    assert before["model.safetensors"] != diagnostic_teacher.assets(tmp_path)["model.safetensors"]


def test_teacher_json_contract_and_model_identity_are_attached_by_harness(task):
    row = response(task)
    teacher = row.pop("teacher")
    assert diagnostic_teacher.parse_completion(task, json.dumps(row), teacher)["teacher"] == teacher
    with pytest.raises(ValueError):
        diagnostic_teacher.parse_completion(task, "```json\n" + json.dumps(row) + "\n```", teacher)
    with pytest.raises(ValueError):
        diagnostic_teacher.parse_completion(task, json.dumps(row | {"teacher": teacher}), teacher)
    with pytest.raises(ValueError):
        diagnostic_teacher.messages(task | {"context_sha256": "0" * 64})


@pytest.mark.parametrize("mode", ["valid", "invalid_json", "too_long", "generation_error"])
def test_teacher_records_failures_and_never_truncates_context(task, mode):
    row = response(task)
    teacher = row.pop("teacher")
    calls = []

    class Tensor:
        shape = (1, 100)

        def to(self, device):
            return self

    class Generated:
        def __getitem__(self, key):
            assert key == (0, slice(100, None))
            return [1, 2, 3]

    def generate(**kwargs):
        calls.append(kwargs)
        if mode == "generation_error":
            raise RuntimeError("test GPU failure")
        return Generated()

    tokenizer = SimpleNamespace(
        apply_chat_template=lambda *a, **k: {"input_ids": Tensor()},
        decode=lambda *a, **k: "not json" if mode == "invalid_json" else json.dumps(row),
    )
    model = SimpleNamespace(
        device="cuda", config=SimpleNamespace(max_position_embeddings=1000), generate=generate
    )
    torch = SimpleNamespace(
        cuda=SimpleNamespace(synchronize=lambda: None, empty_cache=lambda: None),
        inference_mode=nullcontext,
    )
    result = diagnostic_teacher.generate(
        task,
        tokenizer,
        model,
        torch,
        teacher,
        max_input=50 if mode == "too_long" else 500,
        max_new=100,
        seconds=1,
    )
    expected = {
        "valid": "ok",
        "invalid_json": "invalid_proposal",
        "too_long": "context_too_long",
        "generation_error": "generation_failed",
    }
    assert result["status"] == expected[mode]
    assert bool(calls) == (mode != "too_long")
    if calls:
        assert calls[0]["do_sample"] is False
        assert calls[0]["max_new_tokens"] == 100
        assert calls[0]["max_time"] == 1
