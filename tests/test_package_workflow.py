"""Check the release bundle's dependency closure and reproducibility."""

from hashlib import sha256
import json
from pathlib import Path
import posixpath
import re
import tempfile
import unittest
from urllib.parse import unquote, urlsplit
from zipfile import ZipFile

from ispopt.studio.__main__ import html_document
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
                    for link in re.findall(r"\]\(([^)]+)\)", bundle.read(name).decode()):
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
                    "docs/studio/preview.png",
                    "docs/studio/quality.png",
                    "docs/studio/autonomy.png",
                    "docs/autonomous-workflow.md",
                    "docs/autonomy-validation.md",
                    "docs/autonomy-comparison.md",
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
                ):
                    self.assertIn(prefix + relative, names)
                studio = prefix + "ispopt/studio/web/"
                assets = json.loads(bundle.read(studio + "assets.json"))
                for asset in assets["styles"] + assets["scripts"]:
                    with self.subTest(studio_asset=asset):
                        path = Path("ispopt/studio/web", asset)
                        self.assertEqual(bundle.read(prefix + path.as_posix()), path.read_bytes())
                for relative in ("index.html", "preview.png", "quality.png", "autonomy.png"):
                    path = Path("docs/studio", relative)
                    self.assertEqual(bundle.read(prefix + path.as_posix()), path.read_bytes())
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
                    & {"body", "holdout_seed", "secret", "source_code", "workdir"}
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
                reports = {
                    name for name in names if name.startswith(prefix + "benchmark/results/")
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
                                sha256(bundle.read(prefix + relative)).hexdigest(), expected
                            )


if __name__ == "__main__":
    unittest.main()
