import hashlib
import json
import signal
import tarfile

import pytest

from scripts import diagnostic_pace_job as job
from scripts import diagnostic_review as review

SCRIPT = rb"""
import json, os, sys
from pathlib import Path
root = Path.cwd().parent
for name in ('TMPDIR','HF_HOME','TORCH_HOME','XDG_CACHE_HOME','PIP_CACHE_DIR','UV_CACHE_DIR','TEACHER_OUT'):
    assert Path(os.environ[name]).is_relative_to(root), (name, os.environ[name])
assert Path.cwd().name == 'package'
stage = Path(sys.argv[0]).stem
print('fixture stage', stage, flush=True)
if stage == 'diagnostic_stage_teacher':
    assert os.environ['HF_HUB_OFFLINE'] == '0'
    model = Path(sys.argv[sys.argv.index('--model-dir') + 1])
    model.mkdir()
    (model / 'model.safetensors').write_bytes(b'fixture weights never returned')
    target = Path(sys.argv[sys.argv.index('--report') + 1])
    target.write_text('{}')
else:
    assert os.environ['HF_HUB_OFFLINE'] == '1'
    target = Path(sys.argv[sys.argv.index('--out') + 1])
    if stage == 'diagnostic_teacher':
        (target / 'generations.jsonl').write_bytes(b'fixture partial result\n')
        if os.environ.get('DIAGNOSTIC_FIXTURE_FAILURE'):
            raise SystemExit(1)
        (target / 'responses.jsonl').write_text('{}\n')
    else:
        target.write_text('{}\n')
"""


@pytest.fixture
def package(tmp_path):
    source = tmp_path / "source"
    files = {"PACKAGE.json": b"{}", "inputs/teacher-tasks.jsonl": b"{}\n"}
    files.update(
        {
            f"scripts/{name}.py": SCRIPT
            for name in ("diagnostic_stage_teacher", "diagnostic_teacher", "diagnostic_proposals")
        }
    )
    for name, raw in files.items():
        path = source / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw)
    (source / "FILES.sha256").write_bytes(
        "".join(
            hashlib.sha256(raw).hexdigest() + "  " + name + "\n" for name, raw in files.items()
        ).encode()
    )
    (source / "runs").mkdir()
    (source / "runs" / "unrelated-existing-data").write_text("preserve")
    return source


@pytest.mark.parametrize("failure", [False, True])
def test_whole_job_runs_locally_and_publishes_only_bounded_return(
    package, tmp_path, monkeypatch, failure
):
    if failure:
        monkeypatch.setenv("DIAGNOSTIC_FIXTURE_FAILURE", "1")
    else:
        monkeypatch.delenv("DIAGNOSTIC_FIXTURE_FAILURE", raising=False)
    results, local = tmp_path / "results", tmp_path / "node-tmp"
    local.mkdir()
    before = {p.relative_to(package): p.read_bytes() for p in package.rglob("*") if p.is_file()}
    assert job.execute(package, results, "123", local_root=local) == int(failure)
    assert {
        p.relative_to(package): p.read_bytes() for p in package.rglob("*") if p.is_file()
    } == before
    assert list(local.iterdir()) == []
    archive = results / "teacher-123-return.tar.gz"
    assert sorted(p.name for p in results.iterdir()) == [archive.name, archive.name + ".sha256"]
    assert (results / (archive.name + ".sha256")).read_text() == hashlib.sha256(
        archive.read_bytes()
    ).hexdigest() + "  " + archive.name + "\n"
    with tarfile.open(archive) as stream:
        names = stream.getnames()
        assert not any("safetensors" in n or "unrelated-existing-data" in n for n in names)
        status = json.load(stream.extractfile("runs/teacher-123/job.json"))
        assert status["exit_code"] == int(failure)
        assert [s["name"] for s in status["stages"]] == (
            ["stage", "teacher"] if failure else ["stage", "teacher", "ingest"]
        )
        assert (
            stream.extractfile("runs/teacher-123/generations.jsonl").read()
            == b"fixture partial result\n"
        )
    extracted = review.unpack_return(archive, tmp_path / "extracted", package)
    assert (extracted / "job.json").exists()


def test_quota_error_fails_before_download_and_releases_reservation(package, tmp_path, monkeypatch):
    def full(_):
        raise OSError(122, "Disk quota exceeded")

    monkeypatch.setattr(job.os, "fsync", full)
    monkeypatch.setattr(job, "run_stage", lambda *a: pytest.fail("expensive stage called"))
    results = tmp_path / "results"
    with pytest.raises(OSError, match="quota"):
        job.execute(package, results, "123", local_root=tmp_path)
    assert list(results.iterdir()) == []
    assert not list(tmp_path.glob("allfather-diagnostic-*"))


def test_failed_publish_preserves_node_local_evidence(package, tmp_path, monkeypatch):
    def failed(*args):
        raise OSError(122, "late destination failure")

    monkeypatch.setattr(job, "publish", failed)
    results = tmp_path / "results"
    with pytest.raises(OSError, match="late destination"):
        job.execute(package, results, "123", local_root=tmp_path)
    (workspace,) = tmp_path.glob("allfather-diagnostic-123-*")
    assert (workspace / "teacher-123-return.tar.gz").is_file()
    assert (workspace / "package/runs/teacher-123/job.json").is_file()
    assert list(results.iterdir()) == []


def test_signal_records_partial_job_and_exports_before_cleanup(package, tmp_path, monkeypatch):
    def interrupted(*args):
        raise job.JobInterrupted(signal.SIGTERM)

    monkeypatch.setattr(job, "run_stage", interrupted)
    results = tmp_path / "results"
    assert job.execute(package, results, "123", local_root=tmp_path) == 143
    with tarfile.open(results / "teacher-123-return.tar.gz") as archive:
        status = json.load(archive.extractfile("runs/teacher-123/job.json"))
        assert status["error_type"] == "JobInterrupted" and status["exit_code"] == 143
    assert not list(tmp_path.glob("allfather-diagnostic-*"))


def test_existing_returns_are_never_overwritten(tmp_path):
    final = tmp_path / "teacher-123-return.tar.gz"
    final.write_bytes(b"old evidence")
    with pytest.raises(FileExistsError):
        job.reserve_return(tmp_path, "123")
    assert final.read_bytes() == b"old evidence"


def test_changed_input_and_node_tmp_failure_do_not_start_work(package, tmp_path, monkeypatch):
    monkeypatch.setattr(job, "run_stage", lambda *a: pytest.fail("stage called"))
    (package / "inputs/teacher-tasks.jsonl").write_bytes(b"changed")
    with pytest.raises(ValueError, match="checksum"):
        job.execute(package, tmp_path / "results", "123", local_root=tmp_path)
    assert not list((tmp_path / "results").iterdir())
    with pytest.raises(FileNotFoundError):
        job.execute(package, tmp_path / "other-results", "124", local_root=tmp_path / "missing")
    assert not list((tmp_path / "other-results").iterdir())
