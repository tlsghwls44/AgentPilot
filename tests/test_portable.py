"""Archive checks use inert fixtures. They never launch the bundled program."""

import hashlib
import runpy
from pathlib import Path
from types import SimpleNamespace
from zipfile import ZipFile

import pytest


@pytest.fixture
def bundle(tmp_path):
    tools = SimpleNamespace(
        **runpy.run_path(str(Path(__file__).resolve().parents[1] / "packaging/portable.py"))
    )
    # Minimal PE signature for the archive format tests, not an executable.
    image = b"MZ" + bytes(58) + (64).to_bytes(4, "little") + b"PE\0\0\x64\x86"
    (tmp_path / tools.EXE).write_bytes(image)
    (tmp_path / "private.db").write_text("not part of this bundle")
    tools.package(tmp_path)
    return tools


def test_package_allowlist_and_manifest(tmp_path, bundle):
    original = bundle.verify(tmp_path)
    assert original["entries"] == ["AgentPilot.exe", "QUICKSTART.ko.md", "SHA256SUMS.txt"]
    for record in original["artifacts"]:
        content = (tmp_path / record["name"]).read_bytes()
        assert len(content) == record["bytes"]
        assert hashlib.sha256(content).hexdigest() == record["sha256"]
    archive = tmp_path / bundle.ARCHIVE
    with ZipFile(archive) as z:
        assert z.namelist() == original["entries"]
        for line in z.read(bundle.SUMS).decode("ascii").splitlines():
            digest, name = line.split("  ")
            assert hashlib.sha256(z.read(name)).hexdigest() == digest
    archive.unlink()
    bundle.package(tmp_path)
    assert bundle.verify(tmp_path) == original


@pytest.mark.parametrize("key", ["EXE", "ARCHIVE", "SUMS"])
def test_damaged_distribution(tmp_path, bundle, key):
    file = tmp_path / getattr(bundle, key)
    file.write_bytes(file.read_bytes() + b"x")
    with pytest.raises(ValueError):
        bundle.verify(tmp_path)


@pytest.mark.parametrize("extra", ["private.db", "../escape", "user.log"])
def test_extra_entry_even_with_recomputed_checksum(tmp_path, bundle, extra):
    with ZipFile(tmp_path / bundle.ARCHIVE, "a") as archive:
        archive.writestr(extra, b"synthetic")
    (tmp_path / bundle.SUMS).write_bytes(
        bundle.sums(
            {name: (tmp_path / name).read_bytes() for name in (bundle.EXE, bundle.ARCHIVE)}
        )
    )
    with pytest.raises(ValueError, match="Unexpected ZIP"):
        bundle.verify(tmp_path)


def test_invalid_executable(tmp_path, bundle):
    (tmp_path / bundle.EXE).write_bytes(b"invalid")
    with pytest.raises(ValueError, match="Windows x64"):
        bundle.verify(tmp_path)
