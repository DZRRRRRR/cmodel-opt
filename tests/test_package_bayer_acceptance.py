"""Verify release overlay reproducibility and the private-file allowlist."""

import hashlib
import os
from pathlib import Path
from zipfile import ZIP_STORED, ZipFile

import pytest

from scripts import package_bayer_acceptance as package


@pytest.fixture
def source_root(tmp_path):
    root = tmp_path / "checkout"
    for directory, filenames in package.FILES.items():
        for filename in filenames.split():
            source = root / package.EXAMPLE / directory / filename
            source.parent.mkdir(parents=True, exist_ok=True)
            source.write_text(f"Synthetic packaging test file: {filename}\n")
    studio = root / package.STUDIO
    studio.parent.mkdir(parents=True)
    studio.write_text("<html>Synthetic packaging test</html>\n")
    return root


def test_release_reproducibility_and_overlay(tmp_path, source_root):
    example = source_root / package.EXAMPLE
    (example / "private").mkdir()
    (example / "private" / "holdout.bin").write_bytes(b"private")
    (example / "predictor.local.json").write_bytes(b"private")
    (example / "__pycache__").mkdir()
    (example / "__pycache__" / "gate.pyc").write_bytes(b"private")
    (source_root / package.STUDIO.parent / "private.html").write_bytes(b"private")
    first = tmp_path / "first" / "overlay.zip"
    second = tmp_path / "second" / "overlay.zip"
    checksum = package.build(first, root=source_root)
    os.utime(example / "README.md", (123, 456))
    package.build(second, root=source_root)
    assert first.read_bytes() == second.read_bytes()
    digest = hashlib.sha256(first.read_bytes()).hexdigest()
    assert checksum.read_bytes() == f"{digest}  overlay.zip\n".encode()
    package.check_committed(first, root=source_root)
    with ZipFile(package.BASE_ARCHIVE) as base, ZipFile(first) as overlay:
        base_names = set(base.namelist())
        names = overlay.namelist()
        assert names == sorted(names)
        assert set(names).isdisjoint(base_names)
        assert "ispopt-workflow/README.md" in base_names
        assert "ispopt-workflow/examples/bayer_acceptance/README.md" in names
        assert {
            name
            for name in names
            if not name.startswith("ispopt-workflow/examples/bayer_acceptance/")
        } == {"ispopt-workflow/docs/studio/bayer-tradeoff.html"}
        assert not any(
            "private" in name or "__pycache__" in name or ".local." in name
            for name in names
        )
        for info in overlay.infolist():
            assert info.date_time == (1980, 1, 1, 0, 0, 0)
            assert info.compress_type == ZIP_STORED
            assert info.external_attr >> 16 == 0o100644


def test_check_committed_detects_stale_archive_and_checksum(tmp_path, source_root):
    archive = tmp_path / "overlay.zip"
    checksum = package.build(archive, root=source_root)
    checksum.write_bytes(b"not the checksum\n")
    with pytest.raises(ValueError, match="checksum does not match"):
        package.check_committed(archive, root=source_root)
    package.build(archive, root=source_root)
    (source_root / package.EXAMPLE / "README.md").write_text("updated")
    with pytest.raises(ValueError, match="archive does not match"):
        package.check_committed(archive, root=source_root)


@pytest.mark.parametrize("unreviewed", ["missing", "symlink", "sensitive"])
def test_failed_input_validation_preserves_published_archive(
    tmp_path, source_root, unreviewed
):
    archive = tmp_path / "overlay.zip"
    checksum = package.build(archive, root=source_root)
    previous = (archive.read_bytes(), checksum.read_bytes())
    source = source_root / package.EXAMPLE / "README.md"
    source.unlink()
    if unreviewed == "symlink":
        private = tmp_path / "private"
        private.write_text("should never enter release")
        source.symlink_to(private)
    elif unreviewed == "sensitive":
        source.write_text("private location /Users/test/private-input")
    with pytest.raises(ValueError, match="Bayer release input"):
        package.build(archive, root=source_root)
    assert (archive.read_bytes(), checksum.read_bytes()) == previous


def test_base_workflow_archive_cannot_be_replaced():
    with pytest.raises(ValueError, match="base Workflow archive"):
        package.build(package.BASE_ARCHIVE, root=Path("/unused"))
