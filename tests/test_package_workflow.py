"""Check the release bundle's dependency closure and reproducibility."""

from hashlib import sha256
import json
from pathlib import Path
import posixpath
import re
import os
import subprocess
import sys
import tempfile
import unittest
from urllib.parse import unquote, urlsplit
from zipfile import ZIP_STORED, ZipFile, ZipInfo

from ispopt.studio.__main__ import html_document
from scripts.check_workflow_release import _unpack
from scripts.package_workflow import build


def object_keys(value):
    if isinstance(value, dict):
        yield from value
        for child in value.values():
            yield from object_keys(child)
    elif isinstance(value, list):
        for child in value:
            yield from object_keys(child)


class WorkflowBundleTests(unittest.TestCase):
    def test_portable_bundle_contains_frozen_sources_and_review_assets(self):
        with tempfile.TemporaryDirectory() as folder:
            first = Path(folder, "first", "ispopt-workflow.zip")
            second = Path(folder, "second", first.name)
            checksum = build(first)
            second_checksum = build(second)
            contents = first.read_bytes()
            self.assertEqual(contents, second.read_bytes())
            self.assertEqual(checksum.read_bytes(), second_checksum.read_bytes())
            self.assertEqual(
                checksum.read_text(), f"{sha256(contents).hexdigest()}  {first.name}\n"
            )

            with ZipFile(first) as bundle:
                self.assertIsNone(bundle.testzip())
                prefix = "ispopt-workflow/"
                names = set(bundle.namelist())
                self.assertTrue(all(name.startswith(prefix) for name in names))
                for name in sorted(names):
                    if not name.endswith(".md"):
                        continue
                    for link in re.findall(
                        r"\]\(([^)]+)\)", bundle.read(name).decode()
                    ):
                        url = urlsplit(link)
                        if url.scheme or url.netloc or not url.path:
                            continue
                        target = posixpath.normpath(
                            posixpath.join(posixpath.dirname(name), unquote(url.path))
                        )
                        with self.subTest(document=name, link=link):
                            self.assertIn(target, names)
                for relative in (
                    "docs/studio/index.html",
                    "docs/studio/workflow-v2.html",
                    "docs/studio/preview.png",
                    "docs/studio/quality.png",
                    "docs/studio/autonomy.png",
                    "docs/autonomous-workflow.md",
                    "docs/autonomy-validation.md",
                    "docs/autonomy-comparison.md",
                    "docs/algorithm-research.md",
                    "examples/workflow/matf-research.json",
                    "examples/workflow/research/graph.json",
                    "examples/workflow/research/objective.json",
                    "examples/workflow/research/trace.json",
                    "ispopt/workflow/research.py",
                    "ispopt/workflow/research_cli.py",
                    "ispopt/studio/research.py",
                    "tests/studio_research.test.js",
                    "docs/studio/evolution.schema.json",
                    "docs/studio/review.schema.json",
                    "docs/studio/engineering-review.md",
                    "docs/studio/acceptance.md",
                    "docs/area-interface.md",
                    "docs/industrial-review-astra.md",
                    "ispopt/studio/evolution.py",
                    "ispopt/studio/review.py",
                    "ispopt/studio/watch.py",
                    "ispopt/workflow/acceptance.py",
                    "ispopt/workflow/area.py",
                    "ispopt/workflow/autonomous.py",
                    "ispopt/workflow/guidance.py",
                    "tests/studio_quality_math.test.js",
                    "tests/studio_quality_input.test.js",
                    "tests/test_workflow_portability.py",
                    "tests/test_workflow_area.py",
                    "tests/test_workflow_autonomous.py",
                    "tests/test_workflow_guidance.py",
                    "tests/test_studio_autonomy.py",
                    "tests/test_studio_watch.py",
                    "benchmark/results/explore_ab/report.md",
                    "examples/workflow/smoke.sh",
                    "examples/workflow/studio-smoke.sh",
                    "examples/workflow/auto-smoke.sh",
                    "examples/workflow/adaptive_provider.py",
                    "examples/workflow/matf-autonomous.json",
                    "docs/industrial-acceptance.md",
                    "docs/isolation.md",
                    "docs/learning.md",
                    "docs/operations.md",
                    "docs/production-workflow.md",
                    "docs/promotion.md",
                    "docs/verification.md",
                    "ispopt/workflow/learning.py",
                    "ispopt/workflow/operations.py",
                    "ispopt/workflow/promotion.py",
                    "ispopt/workflow/provenance.py",
                    "ispopt/workflow/runtime.py",
                    "ispopt/workflow/verification.py",
                    "ispopt/workflow/worker.py",
                    "ispopt/workflow/worker_entry.py",
                    "ispopt/studio/web/run-evidence.css",
                    "ispopt/studio/web/run-evidence.js",
                    "scripts/check_workflow_release.py",
                ):
                    self.assertIn(prefix + relative, names)
                studio = prefix + "ispopt/studio/web/"
                assets = json.loads(bundle.read(studio + "assets.json"))
                for asset in assets["styles"] + assets["scripts"]:
                    with self.subTest(studio_asset=asset):
                        path = Path("ispopt/studio/web", asset)
                        self.assertEqual(
                            bundle.read(prefix + path.as_posix()), path.read_bytes()
                        )
                for relative in (
                    "index.html",
                    "preview.png",
                    "quality.png",
                    "autonomy.png",
                    "workflow-v2.html",
                ):
                    path = Path("docs/studio", relative)
                    self.assertEqual(
                        bundle.read(prefix + path.as_posix()), path.read_bytes()
                    )
                archive_html = bundle.read(prefix + "docs/studio/index.html").decode()
                embedded = re.search(
                    r'<script type="application/json" id="studio-data">(.*?)</script>',
                    archive_html,
                    re.DOTALL,
                )
                self.assertIsNotNone(embedded)
                payload = json.loads(embedded.group(1))
                self.assertFalse(
                    set(object_keys(payload))
                    & {
                        "body",
                        "holdout_seed",
                        "secret",
                        "source_code",
                        "workdir",
                        "information_trace",
                        "informationTrace",
                    }
                )
                for case in payload["cases"]:
                    if case["id"] not in {"A", "B", "C"}:
                        for group in case["groups"]:
                            for attempt in group["attempts"]:
                                self.assertFalse(attempt.get("images"))
                        continue
                    for group in case["groups"]:
                        for attempt in group["attempts"]:
                            for image in attempt.get("images", []):
                                self.assertEqual(
                                    (image["width"], image["height"], image["crop"]),
                                    (24, 24, "center"),
                                )
                templates = Path(folder) / studio
                for name in names:
                    if name.startswith(studio):
                        bundle.extract(name, folder)
                self.assertEqual(html_document(payload, templates), archive_html)
                fixture_html = bundle.read(
                    prefix + "docs/studio/workflow-v2.html"
                ).decode()
                fixture_data = re.search(
                    r'<script type="application/json" id="studio-data">(.*?)</script>',
                    fixture_html,
                    re.DOTALL,
                )
                self.assertIsNotNone(fixture_data)
                fixture = json.loads(fixture_data.group(1))
                self.assertEqual(html_document(fixture, templates), fixture_html)
                self.assertEqual(len(fixture["cases"]), 1)
                case = fixture["cases"][0]
                self.assertEqual(case["intent"], "smoke")
                self.assertNotIn("PRIVATE_SYNTHETIC_", fixture_html)
                slot = case["evidence"]["trace"]["slots"][0]
                self.assertEqual(
                    slot["design"]["falsifier_result"]["status"], "falsified"
                )
                self.assertEqual(slot["checks"]["failed"], [])
                reports = {
                    name
                    for name in names
                    if name.startswith(prefix + "benchmark/results/")
                }
                self.assertEqual(
                    reports, {prefix + "benchmark/results/explore_ab/report.md"}
                )
                for benchmark in ("matf", "matf_arch"):
                    manifest = json.loads(
                        bundle.read(prefix + f"benchmark/{benchmark}/frozen.json")
                    )
                    for relative, expected in manifest["source_sha256"].items():
                        with self.subTest(benchmark=benchmark, source=relative):
                            self.assertEqual(
                                sha256(bundle.read(prefix + relative)).hexdigest(),
                                expected,
                            )

            expanded, actual_digest, files = _unpack(first, Path(folder) / "expanded")
            self.assertEqual(actual_digest, sha256(contents).hexdigest())
            self.assertEqual(files, len(names))
            env = {
                name: value
                for name, value in os.environ.items()
                if name not in ("PYTHONPATH", "PYTHONHOME")
                and not name.startswith("ISPOPT_")
            }
            version = subprocess.run(
                [sys.executable, "-m", "ispopt.workflow", "--version"],
                cwd=expanded,
                env=env,
                capture_output=True,
                text=True,
                timeout=10,
            )
            self.assertEqual(version.returncode, 0, version.stderr)
            self.assertRegex(version.stdout, r"^ispopt\.workflow 2\.[0-9]+\.[0-9]+")
            for command in (
                "scaffold",
                "doctor",
                "prepare",
                "auto",
                "inspect",
                "verify",
                "research",
                "replay",
                "promote",
            ):
                with self.subTest(offline_help=command):
                    result = subprocess.run(
                        [sys.executable, "-m", "ispopt.workflow", command, "--help"],
                        cwd=expanded,
                        env=env,
                        capture_output=True,
                        text=True,
                        timeout=10,
                    )
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertIn("usage:", result.stdout)
            fixture = Path(folder) / "standalone owner project"
            result = subprocess.run(
                [sys.executable, "-m", "ispopt.workflow", "scaffold", str(fixture)],
                cwd=expanded,
                env=env,
                capture_output=True,
                text=True,
                timeout=10,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(
                json.loads((fixture / "project.json").read_text())["intent"], "smoke"
            )

    def test_unpack_rejects_traversal_and_symlinks_even_with_matching_sha(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            archive = root / "release.zip"
            for name, mode in (
                ("ispopt-workflow/../outside", 0o100644),
                ("ispopt-workflow/linked", 0o120777),
            ):
                entry = ZipInfo(name)
                entry.external_attr = mode << 16
                with ZipFile(archive, "w") as bundle:
                    bundle.writestr(entry, "fictional-entry")
                digest = sha256(archive.read_bytes()).hexdigest()
                archive.with_suffix(".zip.sha256").write_text(
                    f"{digest}  {archive.name}\n"
                )
                with (
                    self.subTest(name=name),
                    self.assertRaisesRegex(ValueError, "unsafe"),
                ):
                    _unpack(archive, root / "expanded")
                self.assertFalse((root / "expanded").exists())

    def test_archive_sources_are_compared_by_content_not_compression(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            archive = root / "release.zip"
            expected = {"fixture.txt": b"expected-content"}

            def create(name, data):
                member = ZipInfo(f"ispopt-workflow/{name}")
                member.external_attr = 0o100644 << 16
                with ZipFile(archive, "w", compression=ZIP_STORED) as zip_file:
                    zip_file.writestr(member, data)
                digest = sha256(archive.read_bytes()).hexdigest()
                archive.with_suffix(".zip.sha256").write_text(
                    f"{digest}  {archive.name}\n"
                )

            create("fixture.txt", b"expected-content")
            self.assertEqual(_unpack(archive, None, expected_members=expected)[2], 1)
            create("fixture.txt", b"stale-content")
            with self.assertRaisesRegex(
                ValueError, "differs from release source: fixture.txt"
            ):
                _unpack(archive, None, expected_members=expected)
            create("different.txt", b"expected-content")
            with self.assertRaisesRegex(ValueError, "inventory differs"):
                _unpack(archive, None, expected_members=expected)


if __name__ == "__main__":
    unittest.main()
