"""Returned artifact verification uses inert fixtures, never GPU/model execution."""

import copy
import io
import json
import tarfile

import pytest

from allfather.eval.execution import digest, make_plan, source_hashes
from scripts import diagnostic_review as review
from scripts.diagnostic_proposals import json_bytes, validate_response
from scripts.diagnostic_stage_teacher import FILES, MODEL, REVISION


def write(path, value, *, lines=False):
    path.parent.mkdir(parents=True, exist_ok=True)
    content = "".join(json.dumps(r) + "\n" for r in value) if lines else json.dumps(value) + "\n"
    path.write_text(content, encoding="utf-8", newline="\n")


@pytest.fixture
def returned(tmp_path):
    package, run = tmp_path / "package", tmp_path / "run"
    run.mkdir()
    for name in (
        "src/allfather/fixture.py",
        "scripts/diagnostic_teacher.py",
        "scripts/diagnostic_proposals.py",
    ):
        target = package / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("raise AssertionError('packaged code must not execute')\n")
    tasks = []
    for case_id in ("case-one", "case-two"):
        context = {
            "repo": "fixture/project",
            "base_commit": "a" * 40,
            "issue": "<script>alert('fixture')</script>",
            "source_actions": [{"id": "source-1", "path": "main.py"}],
        }
        tasks.append(
            {
                "id": case_id,
                "schema": "diagnostic-teacher-request-v1",
                "context": context,
                "context_sha256": digest(json_bytes(context)),
                "instructions": "fixture",
            }
        )
    write(package / "inputs/teacher-tasks.jsonl", tasks, lines=True)
    write(
        package / "PACKAGE.json", {"task_ids": [t["id"] for t in tasks], "source_commit": "b" * 40}
    )
    (package / "FILES.sha256").write_bytes(
        "".join(
            digest(p.read_bytes()) + "  " + p.relative_to(package).as_posix() + "\n"
            for p in sorted(package.rglob("*"))
            if p.is_file()
        ).encode()
    )
    assets = {name: "c" * 64 for name in FILES}
    teacher = {"model": MODEL, "revision": "sha256:" + digest(json_bytes(assets))}
    recipe = {
        "schema": "diagnostic-teacher-run-v1",
        "tasks_sha256": digest((package / "inputs/teacher-tasks.jsonl").read_bytes()),
        "sources": source_hashes(
            package, ["scripts/diagnostic_teacher.py", "scripts/diagnostic_proposals.py"]
        ),
        "max_input_tokens": 12000,
        "max_new_tokens": 4096,
        "generation_seconds": 120,
        "decoding": "greedy",
        "seed": 37,
        "teacher": teacher,
        "assets": assets,
        "python": "fixture",
        "libraries": {"torch": "fixture", "transformers": "fixture"},
    }
    items = {
        t["id"]: {
            "repo": t["context"]["repo"],
            "base_commit": t["context"]["base_commit"],
            "text": t["context"]["issue"],
        }
        for t in tasks
    }
    plan = make_plan(list(items), items, recipe, 37)
    write(run / "generations.execution.json", plan)
    identity = digest((run / "generations.execution.json").read_bytes())
    rows = []
    for case_id in plan["ids"]:
        task = next(t for t in tasks if t["id"] == case_id)
        completion = {
            "id": case_id,
            "context_sha256": task["context_sha256"],
            "hypotheses": [
                {"id": h, "claim": "fixture claim", "evidence_ids": []} for h in ("h1", "h2")
            ],
            "actions": [
                {
                    "id": a,
                    "description": "fixture check",
                    "source_paths": ["main.py"],
                    "script": "raise AssertionError('proposal must not execute')",
                    "estimated_seconds": 1,
                    "predictions": {"h1": "same", "h2": "same"},
                }
                for a in ("a1", "a2")
            ],
        }
        rows.append(
            {
                "id": case_id,
                "status": "ok",
                "seconds": 1,
                "completion": json.dumps(completion),
                "response": completion | {"teacher": teacher},
                "execution_manifest_sha256": identity,
            }
        )
    write(run / "generations.jsonl", rows, lines=True)
    return package, run, tasks, plan, rows


def test_review_complete_and_exports_revalidate_without_execution(returned, tmp_path):
    package, run, tasks, plan, rows = returned
    write(run / "responses.jsonl", [r["response"] for r in rows], lines=True)
    write(
        run / "proposals.jsonl",
        [
            validate_response(next(t for t in tasks if t["id"] == r["id"]), r["response"])
            for r in rows
        ],
        lines=True,
    )
    report = review.audit(package, run)
    assert report["complete"] and report["valid_proposals"] == 2
    assert not report["training_eligible"]
    assert "summary.json" in report["missing_artifacts"]
    pool = report["cases"][0]["action_pool"]
    assert pool["non_discriminating_actions"] == ["a1", "a2"]
    assert pool["indistinguishable_hypotheses"] == [["h1", "h2"]]
    assert pool["identical_script_groups"] == [["a1", "a2"]]
    rendered = review.render(report)
    assert "<script>" not in rendered and "&lt;script&gt;" in rendered
    assert "default-src 'none'" in rendered
    out = tmp_path / "review"
    review.main(["--package", str(package), "--run", str(run), "--out", str(out)])
    reviews = [json.loads(line) for line in (out / "reviews.jsonl").read_text().splitlines()]
    assert len(reviews) == 4 and all(r["decision"] == "pending" for r in reviews)
    with pytest.raises(FileExistsError):
        review.main(["--package", str(package), "--run", str(run), "--out", str(out)])


def test_review_keeps_partial_and_failed_cases(returned):
    package, run, tasks, plan, rows = returned
    row = {k: v for k, v in rows[0].items() if k != "response"}
    row.update(status="invalid_proposal", completion="not JSON", detail="fixture invalid output")
    write(run / "generations.jsonl", [row], lines=True)
    report = review.audit(package, run)
    assert report["expected_cases"] == 2 and report["recorded_cases"] == 1
    assert report["statuses"] == {c["status"]: 1 for c in report["cases"]}
    assert set(report["statuses"]) == {"invalid_proposal", "not_recorded"}
    assert not report["complete"]


@pytest.mark.parametrize(
    "script,flags",
    [
        (
            '{"observation": "atomic"}',
            ["literal_observation_not_predicted", "literal_only_no_output"],
        ),
        (
            '{"observation": "import json\\nprint(42)"}',
            [
                "literal_observation_not_predicted",
                "literal_only_no_output",
                "program_text_inside_literal_observation",
            ],
        ),
        ('{"observation": "expected"}', ["literal_only_no_output"]),
        ("", ["empty_script_no_output"]),
        ('import json\nprint(json.dumps({"observation": "expected"}))', []),
        ('{"observation": dangerous_call()}', []),
    ],
)
def test_review_flags_inert_literals_without_executing_or_claiming_other_code_safe(script, flags):
    assert review.script_findings({"script": script, "predictions": {"h1": "expected"}}) == flags


def test_review_handles_failure_before_generation(returned):
    package, run, *_ = returned
    (run / "generations.execution.json").unlink()
    (run / "generations.jsonl").unlink()
    report = review.audit(package, run)
    assert report["statuses"] == {"not_recorded": 2}
    assert not report["complete"]


def test_review_valid_summary_and_setup(returned):
    package, run, tasks, plan, rows = returned
    identity = digest((run / "generations.execution.json").read_bytes())
    write(
        run / "summary.json",
        {
            "schema": "diagnostic-teacher-summary-v1",
            "execution_manifest_sha256": identity,
            "teacher": plan["recipe"]["teacher"],
            "cases": 2,
            "valid_proposals": 2,
            "generation_seconds": 2,
            "generation_sha256": digest((run / "generations.jsonl").read_bytes()),
            "training_eligible": False,
        },
    )
    write(run / "setup-1.json", {"execution_manifest_sha256": identity, "preparation_seconds": 3})
    report = review.audit(package, run)
    assert report["complete"]
    assert "setup-1.json" in report["artifact_sha256"]
    assert report["missing_artifacts"] == ["download.json"]


@pytest.mark.parametrize(
    "cache_name,legacy",
    [
        (f".cache/huggingface/trees/{REVISION}.json", True),
        (".cache/unexpected.json", True),
        (f".cache/huggingface/trees/{REVISION}.json", False),
    ],
)
def test_legacy_tree_metadata_keeps_original_identity_but_other_assets_are_rejected(
    returned, cache_name, legacy, monkeypatch
):
    package, run, tasks, plan, rows = returned
    if legacy:
        monkeypatch.setattr(
            review,
            "LEGACY_ASSET_SCANNER_SHA256",
            plan["recipe"]["sources"]["scripts/diagnostic_teacher.py"],
        )
    plan["recipe"]["assets"][cache_name] = "e" * 64
    teacher = {"model": MODEL, "revision": "sha256:" + digest(json_bytes(plan["recipe"]["assets"]))}
    plan["recipe"]["teacher"] = teacher
    write(run / "generations.execution.json", plan)
    identity = digest((run / "generations.execution.json").read_bytes())
    for row in rows:
        row["execution_manifest_sha256"] = identity
        row["response"]["teacher"] = teacher
    write(run / "generations.jsonl", rows, lines=True)
    if legacy and cache_name.endswith(f"/{REVISION}.json"):
        result = review.audit(package, run)
        assert result["cases"][0]["generation"]["response"]["teacher"] == teacher
        assert result["execution_manifest_sha256"] == identity
    else:
        with pytest.raises(ValueError, match="asset hashes"):
            review.audit(package, run)


class _ZeroStream(io.RawIOBase):
    def __init__(self, remaining: int) -> None:
        self._remaining = remaining

    def readable(self) -> bool:
        return True

    def read(self, size: int = -1) -> bytes:
        if self._remaining <= 0:
            return b""
        n = self._remaining if size is None or size < 0 else min(size, self._remaining)
        self._remaining -= n
        return b"\0" * n


def return_archive(target, package, run, mutation=None):
    with tarfile.open(target, "w:gz") as archive:
        for name in ("PACKAGE.json", "FILES.sha256"):
            archive.add(package / name, arcname=name)
        archive.add(run, arcname="runs/teacher-123")
        if mutation:
            member = tarfile.TarInfo(
                {
                    "traversal": "../escape",
                    "link": "runs/logs/teacher-123.log",
                    "another_job": "runs/logs/teacher-456.log",
                    "duplicate": "PACKAGE.json",
                    "oversized": "runs/logs/teacher-123.log",
                }[mutation]
            )
            if mutation == "link":
                member.type, member.linkname = tarfile.SYMTYPE, "../../outside"
            if mutation == "oversized":
                member.size = 33 * 2**20
                archive.addfile(member, _ZeroStream(member.size))
            else:
                archive.addfile(member)
        else:
            content = b"fixture log only"
            member = tarfile.TarInfo("runs/logs/teacher-123.log")
            member.size = len(content)
            archive.addfile(member, io.BytesIO(content))


def test_return_archive_audits_without_extracting_code(returned, tmp_path):
    package, run, *_ = returned
    target = tmp_path / "return.tar.gz"
    return_archive(target, package, run)
    out = tmp_path / "packet"
    review.main(["--package", str(package), "--archive", str(target), "--out", str(out)])
    report = json.loads((out / "audit.json").read_text())
    assert report["return_archive_sha256"] == digest(target.read_bytes())
    assert report["valid_proposals"] == 2


@pytest.mark.parametrize("mutation", ["traversal", "link", "another_job", "duplicate", "oversized"])
def test_return_archive_rejects_unsafe_or_mixed_layout(returned, tmp_path, mutation):
    package, run, *_ = returned
    target = tmp_path / "return.tar.gz"
    return_archive(target, package, run, mutation)
    destination = tmp_path / "extracted"
    with pytest.raises(ValueError):
        review.unpack_return(target, destination, package)
    assert not destination.exists()


def test_node_local_job_status_survives_archive_review(returned, tmp_path):
    package, run, *_ = returned
    write(
        run / "job.json",
        {
            "schema": "diagnostic-node-local-job-v1",
            "job_id": "123",
            "exit_code": 1,
            "training_eligible": False,
        },
    )
    target = tmp_path / "return.tar.gz"
    return_archive(target, package, run)
    report = review.read_report(package, archive=target)
    assert report["job"]["exit_code"] == 1
    assert report["valid_proposals"] == 2  # Job status is separate from proposal validity.
    assert "job.json" in report["artifact_sha256"]


@pytest.mark.parametrize(
    "mutation",
    [
        "source",
        "context",
        "recipe",
        "identity",
        "order",
        "response",
        "completion",
        "timing",
        "status",
        "summary",
        "export",
        "orphan",
        "asset_hash",
        "setup",
    ],
)
def test_review_rejects_inconsistent_artifacts(returned, mutation):
    package, run, tasks, plan, rows = returned
    if mutation == "source":
        (package / "src/allfather/fixture.py").write_text("changed")
    elif mutation == "context":
        tasks[0]["context"]["issue"] = "changed"
        write(package / "inputs/teacher-tasks.jsonl", tasks, lines=True)
    elif mutation == "recipe":
        plan["recipe"]["max_new_tokens"] = 9000
        write(run / "generations.execution.json", plan)
    elif mutation == "asset_hash":
        plan["recipe"]["assets"][FILES[0]] = "d" * 64
        write(run / "generations.execution.json", plan)
    elif mutation == "summary":
        write(run / "summary.json", {"cases": 200})
    elif mutation == "export":
        write(run / "responses.jsonl", [rows[0]["response"]], lines=True)
    elif mutation == "orphan":
        (run / "generations.execution.json").unlink()
    elif mutation == "setup":
        write(
            run / "setup-1.json",
            {"preparation_seconds": 1, "execution_manifest_sha256": "incorrect"},
        )
    else:
        if mutation == "identity":
            rows[0]["execution_manifest_sha256"] = "incorrect"
        elif mutation == "order":
            rows.reverse()
        elif mutation == "response":
            rows[0]["response"] = copy.deepcopy(rows[0]["response"])
            rows[0]["response"]["hypotheses"][0]["claim"] = "changed"
        elif mutation == "completion":
            rows[0]["completion"] = "invalid JSON"
        elif mutation == "timing":
            rows[0]["seconds"] = -1
        elif mutation == "status":
            rows[0]["status"] = "discarded"
        write(run / "generations.jsonl", rows, lines=True)
    with pytest.raises(ValueError):
        review.audit(package, run)
