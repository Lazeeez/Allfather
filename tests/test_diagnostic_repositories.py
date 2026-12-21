import copy
import json
import subprocess
import sys

import pytest

from allfather.diagnosis import docker_runner
from allfather.diagnosis.execution import capture
from allfather.diagnosis.snapshot import Snapshot, SnapshotError, safe_path
from scripts import diagnostic_repositories as pilot

IMAGE = "sha256:" + "a" * 64


@pytest.fixture
def repository(tmp_path):
    repo = tmp_path / "cache" / "example__project.git"
    repo.mkdir(parents=True)

    def git(*args):
        return subprocess.check_output(["git", "-C", str(repo), *args]).decode().strip()

    git("init", "--quiet")
    (repo / "main.py").write_text("value = 1\n", encoding="utf-8")
    (repo / "pyproject.toml").write_text("[project]\nname='example'\n", encoding="utf-8")
    git("add", "main.py", "pyproject.toml")
    git(
        "-c",
        "user.name=Test",
        "-c",
        "user.email=test@example.invalid",
        "-c",
        "commit.gpgsign=false",
        "commit",
        "--quiet",
        "-m",
        "fixture",
    )
    commit = git("rev-parse", "HEAD")
    (repo / "main.py").write_text("changed outside commit\n", encoding="utf-8")
    return repo, commit


def case(commit):
    return {
        "id": "example/project#2",
        "repo": "example/project",
        "issue": 1,
        "base_commit": commit,
        "text": "main.py returns the wrong value",
        "probes": [],
    }


def test_bounded_capture_records_failure_timeout_and_output_overflow():
    def run(script, **kwargs):
        return capture([sys.executable, "-I", "-S", "-c", script], **kwargs)

    assert run("print('hello')", seconds=3)["output"].strip() == "hello"
    assert run("raise SystemExit(7)", seconds=3)["returncode"] == 7
    assert run("import time; time.sleep(10)", seconds=0.2)["status"] == "timeout"
    overflow = run("import sys; sys.stdout.write('x'*1000000)", seconds=3, max_bytes=100)
    assert overflow["status"] == "output_limit"
    assert len(overflow["output"]) == 100
    assert overflow["truncated"]
    assert capture(["nonexistent-diagnostic-command-82910"], seconds=1)["status"] == "launch_error"


@pytest.mark.parametrize(
    "path",
    [
        "../a.py",
        "/a.py",
        "a\\b.py",
        "a/../b.py",
        ".git/config",
        "A/.GIT/config",
        "a:stream",
        "CON.txt",
        "a/aux",
        "a./file",
        "a//file",
    ],
)
def test_snapshot_rejects_unsafe_paths(path):
    with pytest.raises(SnapshotError):
        safe_path(path)


def test_snapshot_reads_commit_and_exports_only_declared_files(repository, tmp_path):
    repo, commit = repository
    snapshot = Snapshot(repo, commit)
    assert snapshot.read("main.py") == b"value = 1\n"
    excerpt = snapshot.excerpt("main.py", max_chars=5)
    assert excerpt["text"] == "value"
    assert excerpt["truncated"]
    destination = tmp_path / "export"
    manifest = snapshot.materialize(destination, ["main.py"])
    assert manifest["scope"] == "explicit_selected_files"
    assert [p.name for p in destination.iterdir()] == ["main.py"]
    with pytest.raises(SnapshotError, match="empty"):
        snapshot.materialize(destination, ["main.py"])
    with pytest.raises(SnapshotError, match="limit"):
        Snapshot(repo, commit, max_file_bytes=2).read("main.py")
    with pytest.raises(SnapshotError, match="full"):
        Snapshot(repo, "HEAD")
    snapshot.entries["link.py"] = snapshot.entries["main.py"] | {"mode": "120000"}
    with pytest.raises(SnapshotError, match="symlinks"):
        snapshot.read("link.py")


def test_docker_command_has_limits_no_network_and_only_readonly_mounts(tmp_path):
    args = docker_runner.command(
        IMAGE, "allfather-diagnostic-" + "0" * 32, tmp_path / "source", tmp_path / "probe"
    )
    for option in (
        "--pull=never",
        "--network=none",
        "--read-only",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        "--pids-limit=64",
        "--memory=512m",
        "--cpus=1",
        "--user=65534:65534",
    ):
        assert option in args
    mounts = [args[i + 1] for i, v in enumerate(args) if v == "--mount"]
    assert len(mounts) == 2 and all(m.endswith(",readonly") for m in mounts)
    with pytest.raises(ValueError, match="immutable"):
        docker_runner.command(
            "python:latest", "allfather-diagnostic-" + "0" * 32, tmp_path, tmp_path
        )


@pytest.mark.parametrize("status", ["timeout", "output_limit", "nonzero_exit", "ok"])
def test_docker_always_cleans_up_and_records_observations(repository, monkeypatch, status):
    calls = []

    def fake(argv, **kwargs):
        calls.append(argv)
        if argv[1] == "rm":
            return {"status": "ok", "output": "removed", "seconds": 0}
        return {"status": status, "output": '{"observation":{"value":1}}', "seconds": 0}

    monkeypatch.setattr(docker_runner, "capture", fake)
    row = docker_runner.execute(Snapshot(*repository), ["main.py"], b"print('probe')", IMAGE)
    assert row["status"] == status
    assert calls[-1][:3] == ["docker", "rm", "--force"]
    assert calls[-1][-1] == calls[0][calls[0].index("--name") + 1]
    assert row["observation"] == ({"value": 1} if status == "ok" else None)


def test_docker_rejects_remote_context(monkeypatch):
    monkeypatch.delenv("DOCKER_HOST", raising=False)
    monkeypatch.setattr(
        docker_runner, "capture", lambda *a, **k: {"status": "ok", "output": "ssh://remote"}
    )
    with pytest.raises(RuntimeError, match="local Docker"):
        docker_runner.resolve_image("python:3.12-slim")


@pytest.mark.parametrize("output", ["not json", "[]", "{}", '{"observation":NaN}'])
def test_invalid_probe_output_is_an_explicit_failure(repository, monkeypatch, output):
    monkeypatch.setattr(
        docker_runner, "capture", lambda *a, **k: {"status": "ok", "output": output}
    )
    result = docker_runner.execute(Snapshot(*repository), ["main.py"], b"pass", IMAGE)
    assert result["status"] == "invalid_observation"
    assert result["observation"] is None


def test_docker_cleanup_failure_is_not_success(repository, monkeypatch):
    def fake(argv, **kwargs):
        return {"status": "timeout" if argv[1] == "rm" else "ok", "output": '{"observation":1}'}

    monkeypatch.setattr(docker_runner, "capture", fake)
    result = docker_runner.execute(Snapshot(*repository), ["main.py"], b"pass", IMAGE)
    assert result["status"] == "cleanup_error"
    assert result["execution_status"] == "ok"
    assert result["observation"] is None


def test_selection_ignores_private_labels_and_preserves_issue_cohorts():
    rows = [
        case("a" * 40) | {"language": "python", "gold_functions": object(), "gold_files": object()},
        case("b" * 40)
        | {"id": "example/project#3", "language": "python", "gold_functions": object()},
    ]
    selected = pilot.prepare(rows, projects=1, issues=1)
    assert selected == pilot.prepare(list(reversed(rows)), projects=1, issues=1)
    assert len(selected["cases"]) == 2
    pilot.validate(selected)
    contaminated = copy.deepcopy(selected)
    contaminated["cases"][0]["gold_functions"] = []
    with pytest.raises(ValueError, match="nonpublic"):
        pilot.validate(contaminated)


def test_source_only_collection_plan_resume_and_input_binding(repository, tmp_path, monkeypatch):
    repo, commit = repository
    manifest = pilot.prepare([case(commit) | {"language": "python"}])
    path = tmp_path / "manifest.json"
    path.write_text(json.dumps(manifest), encoding="utf-8")
    out = tmp_path / "run"
    args = ["run", "--manifest", str(path), "--cache", str(repo.parent), "--out", str(out)]
    original = pilot.collect

    def forbidden(*args, **kwargs):
        raise AssertionError("plan/resume must not collect or execute")

    monkeypatch.setattr(pilot, "collect", forbidden)
    assert pilot.main([*args, "--plan-only"]) == 0
    monkeypatch.setattr(pilot, "collect", original)
    assert pilot.main(args) == 0
    target = out / "observations.jsonl"
    before = target.read_bytes()
    row = json.loads(before)
    assert row["candidate_source_paths"] == ["main.py", "pyproject.toml"]
    assert row["observations"][0]["evidence"]["text"] == "value = 1\n"
    assert not json.loads((out / "summary.json").read_bytes())["training_eligible"]
    monkeypatch.setattr(pilot, "collect", forbidden)
    assert pilot.main(args) == 0
    assert target.read_bytes() == before
    manifest["cases"][0]["text"] = "changed issue"
    path.write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(ValueError, match="changed"):
        pilot.main(args)


def test_missing_snapshot_is_explicit_not_silently_dropped(tmp_path):
    result = pilot.collect(case("a" * 40), tmp_path, None)
    assert result["status"] == "snapshot_unavailable"
    assert result["observations"] == []
