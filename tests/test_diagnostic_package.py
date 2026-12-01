import io
import tarfile

import pytest

from allfather.eval.execution import digest
from scripts.diagnostic_package import write_package


def test_package_checksums_are_linux_compatible_and_content_is_preserved(tmp_path):
    target = tmp_path / "pilot.tar.gz"
    source = {"src/a.py": b"# source\n", "inputs/data.json": b'{"text":"unicode: \xc3\xa9"}\n'}
    result = write_package(target, source)
    sidecar = target.with_name(target.name + ".sha256").read_bytes()
    assert sidecar == (digest(target.read_bytes()) + "  pilot.tar.gz\n").encode()
    assert b"\r" not in sidecar
    with tarfile.open(fileobj=io.BytesIO(target.read_bytes())) as archive:
        assert all(m.isfile() for m in archive)
        checksums = archive.extractfile("pilot/FILES.sha256").read()
        assert b"\r" not in checksums
        for line in checksums.decode().splitlines():
            sha, name = line.split("  ", 1)
            assert archive.extractfile("pilot/" + name).read() == source[name]
            assert sha == digest(source[name])
    again = tmp_path / "another-folder" / "pilot.tar.gz"
    write_package(again, source)
    assert target.read_bytes() == again.read_bytes()
    assert result["files"] == 3
    with pytest.raises(FileExistsError):
        write_package(target, source)


@pytest.mark.parametrize(
    "path", ["../outside", "/absolute", "C:/outside", "a\\b", "a/./b", "a\nb", "FILES.sha256"]
)
def test_package_rejects_invalid_paths(tmp_path, path):
    with pytest.raises(ValueError):
        write_package(tmp_path / "pilot.tar.gz", {path: b"fixture"})
    assert not (tmp_path / "pilot.tar.gz").exists()
