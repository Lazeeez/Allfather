"""Pinned staging contracts without network access or model weights."""

import json
from types import SimpleNamespace

import pytest

from scripts import diagnostic_stage_teacher as staging


@pytest.mark.parametrize("failure", [None, "network", "missing"])
def test_stage_pins_download_and_preserves_failures(tmp_path, monkeypatch, failure):
    monkeypatch.setattr(staging.shutil, "disk_usage", lambda p: SimpleNamespace(free=100 * 2**30))
    directory, report = tmp_path / "model", tmp_path / "download.json"

    def download(**kwargs):
        assert kwargs["revision"] == staging.REVISION
        assert kwargs["allow_patterns"] == staging.FILES
        assert kwargs["token"] is False
        if failure == "network":
            raise OSError("fixture network failure")
        for name in staging.FILES[1:] if failure == "missing" else staging.FILES:
            (directory / name).write_text("fixture", encoding="utf-8")

    if failure:
        with pytest.raises((OSError, ValueError)):
            staging.stage(directory, report, download)
    else:
        staging.stage(directory, report, download)
    result = json.loads(report.read_text())
    assert result["status"] == ("failed" if failure else "complete")
    assert result["seconds"] >= 0
    with pytest.raises(FileExistsError):
        staging.stage(directory, report, download)


def test_stage_refuses_low_disk_before_download(tmp_path, monkeypatch):
    monkeypatch.setattr(staging.shutil, "disk_usage", lambda p: SimpleNamespace(free=1))
    report = tmp_path / "download.json"
    with pytest.raises(ValueError, match="25 GiB"):
        staging.stage(tmp_path / "model", report, lambda **kwargs: pytest.fail("download called"))
    assert not report.exists()
