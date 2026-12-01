import copy

import pytest

from scripts.diagnostic_dependency_audit import analyze


def wheel(tag, *, python=">=3.8", yanked=False):
    return {
        "filename": f"editdistance-0.8.1-{tag}.whl",
        "packagetype": "bdist_wheel",
        "yanked": yanked,
        "requires_python": python,
    }


@pytest.fixture
def inputs():
    return (
        {"project": {"requires-python": ">=3.13,<3.14", "dependencies": ["editdistance==0.8.1"]}},
        {
            "info": {"name": "editdistance", "version": "0.8.1", "requires_python": ">=3.8"},
            "urls": [wheel("cp312-cp312-win_amd64")],
        },
    )


def target(report):
    return next(
        t for t in report["targets"] if t["python"] == "3.13" and t["platform"] == "win_amd64"
    )


def test_missing_wheels_do_not_establish_incompatibility_or_allow_project_downgrade(inputs):
    report = analyze(*inputs)
    assert not target(report)["compatible_non_yanked_wheels"]
    assert target(report)["project_python_allowed"] and target(report)["release_python_allowed"]
    older = next(
        t for t in report["targets"] if t["python"] == "3.12" and t["platform"] == "win_amd64"
    )
    assert older["compatible_non_yanked_wheels"] and not older["project_python_allowed"]
    assert report["build_success"] is None and not report["root_cause_verified"]


@pytest.mark.parametrize("tag", ["cp38-abi3-win_amd64", "py3-none-any", "cp313-cp313-win_amd64"])
def test_accepts_compatible_abi_and_universal_wheels(inputs, tag):
    project, metadata = inputs
    metadata["urls"].append(wheel(tag))
    assert len(target(analyze(project, metadata))["compatible_non_yanked_wheels"]) == 1


@pytest.mark.parametrize(
    "artifact",
    [
        wheel("cp313-cp313-win_amd64", yanked=True),
        wheel("cp313-cp313-win_amd64", python="<3.13"),
        wheel("cp313-cp313t-win_amd64"),
        wheel("cp313-cp313-win_arm64"),
    ],
)
def test_filters_yanked_python_abi_and_platform_mismatches(inputs, artifact):
    project, metadata = inputs
    metadata["urls"].append(copy.deepcopy(artifact))
    assert not target(analyze(project, metadata))["compatible_non_yanked_wheels"]


def test_rejects_changed_pin_and_mixed_release_metadata(inputs):
    project, metadata = inputs
    project["project"]["dependencies"] = ["editdistance>=0.8.1"]
    with pytest.raises(ValueError, match="pin"):
        analyze(project, metadata)
    project["project"]["dependencies"] = ["editdistance==0.8.1"]
    metadata["urls"].append(
        wheel("cp313-cp313-win_amd64") | {"filename": "other-0.8.1-cp313-cp313-win_amd64.whl"}
    )
    with pytest.raises(ValueError, match="another release"):
        analyze(project, metadata)
