"""Build a deterministic Bayer acceptance overlay for the Workflow 4.1 ZIP."""

import argparse
import hashlib
import re
import tempfile
from pathlib import Path
from zipfile import ZIP_STORED, ZipFile, ZipInfo


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_ARCHIVE = ROOT / "dist/ispopt-bayer-acceptance.zip"
BASE_ARCHIVE = ROOT / "dist/ispopt-workflow.zip"
BUNDLE_ROOT = "ispopt-workflow"
EXAMPLE = Path("examples/bayer_acceptance")
STUDIO = Path("docs/studio/bayer-tradeoff.html")
FILES = {
    "": (
        "README.md __init__.py __main__.py company-report.example.json conftest.py fixture_predictor.py "
        "gate.py pairs.example.json precheck.py predictor.company.example.json predictor.example.json "
        "predictor.py quality.json quality.py report.py task.json test_cli.py test_gate.py "
        "test_integration.py test_precheck.py test_predictor.py test_quality.py test_report.py "
        "test_tradeoff.py test_view.py tradeoff.py view.py"
    ),
    "demo": (
        "README.md __main__.py adapter.py area-shortfall.c cfa-fail.c development.json "
        "holdout.json iq.json kernel.h original.c pass.c portfolio-cfa.c portfolio-cheap.c "
        "portfolio-dominated.c portfolio-near.c portfolio-project.json portfolio-strict.c "
        "project.json propose.py train.json"
    ),
}

_SENSITIVE = re.compile(
    rb"/(?:Users|home|private/var/folders)/|[A-Za-z]:\\(?:Users|Documents and Settings)\\"
    rb"|-----BEGIN [A-Z ]*PRIVATE KEY-----|gh[pousr]_[A-Za-z0-9]{20,}"
    rb"|github_pat_[A-Za-z0-9_]{20,}|sk-(?:proj-)?[A-Za-z0-9_-]{28,}|AKIA[A-Z0-9]{16}"
)


def members(root):
    """Yield reviewed files only, irrespective of extra files in the checkout."""
    root = root.resolve()
    examples = (
        EXAMPLE / folder / filename
        for folder, filenames in FILES.items()
        for filename in filenames.split()
    )
    for relative in sorted([*examples, STUDIO]):
        source = root / relative
        if source.resolve() != source or not source.is_file():
            raise ValueError(f"expected a regular Bayer release input: {relative}")
        content = source.read_bytes()
        if _SENSITIVE.search(content):
            raise ValueError(f"sensitive pattern in Bayer release input: {relative}")
        yield f"{BUNDLE_ROOT}/{relative.as_posix()}", content


def _checksum_path(archive):
    return archive.with_suffix(archive.suffix + ".sha256")


def _write_archive(archive, root):
    with ZipFile(archive, "w", compression=ZIP_STORED) as bundle:
        for name, content in members(root):
            info = ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            bundle.writestr(info, content)
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    _checksum_path(archive).write_bytes(f"{digest}  {archive.name}\n".encode("utf-8"))


def _validate_output(archive):
    if archive.suffix != ".zip":
        raise ValueError("archive path must end in .zip")
    if archive.resolve() == BASE_ARCHIVE:
        raise ValueError("the base Workflow archive must remain untouched")


def build(output, *, root=ROOT):
    """Write the overlay and its checksum after validating every input."""
    _validate_output(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as temporary:
        pending = Path(temporary) / output.name
        _write_archive(pending, root)
        pending.replace(output)
        _checksum_path(pending).replace(_checksum_path(output))
    return _checksum_path(output)


def check_committed(archive, *, root=ROOT):
    """Rebuild against current sources and compare both published files."""
    _validate_output(archive)
    checksum = _checksum_path(archive)
    with tempfile.TemporaryDirectory() as temporary:
        expected = Path(temporary) / archive.name
        _write_archive(expected, root)
        if archive.read_bytes() != expected.read_bytes():
            raise ValueError("Bayer archive does not match current release sources")
        if checksum.read_bytes() != _checksum_path(expected).read_bytes():
            raise ValueError(
                "Bayer archive checksum does not match current release sources"
            )


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--output", type=Path, default=DEFAULT_ARCHIVE)
    action.add_argument(
        "--check-committed",
        nargs="?",
        type=Path,
        const=DEFAULT_ARCHIVE,
        metavar="ZIP",
        help="check the ZIP and its sibling SHA-256 file against a fresh build",
    )
    args = parser.parse_args(argv)
    try:
        if args.check_committed is not None:
            check_committed(args.check_committed)
            print(f"Verified {args.check_committed} and its SHA-256 file")
        else:
            checksum = build(args.output)
            print(args.output)
            print(checksum)
    except (OSError, ValueError) as error:
        parser.exit(2, f"package_bayer_acceptance: {error}\n")


if __name__ == "__main__":
    main()
