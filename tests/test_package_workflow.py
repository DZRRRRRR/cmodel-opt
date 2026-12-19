"""Check the release bundle's dependency closure and reproducibility."""

from hashlib import sha256
from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
import posixpath
import re
import os
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import unquote, urlsplit
from zipfile import ZIP_STORED, ZipFile, ZipInfo

from ispopt.studio.__main__ import html_document
from scripts.check_workflow_release import _qualify_cycle, _unpack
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
    def test_native_qualification_flag_and_report(self):
        cli = [sys.executable, "-m", "scripts.check_workflow_release"]
        for arguments, returncode, message in (
            (["--help"], 0, "--qualify-cycle"),
            (
                ["--check-committed", "unused.zip", "--qualify-cycle"],
                2,
                "separate archive provenance check",
            ),
        ):
            with self.subTest(arguments=arguments):
                result = subprocess.run(
                    cli + arguments, capture_output=True, text=True, timeout=10
                )
                self.assertEqual(result.returncode, returncode)
                self.assertIn(
                    message, result.stdout if returncode == 0 else result.stderr
                )

        valid = {
            "scope": "SYNTHETIC SOFTWARE VERIFICATION ONLY",
            "mode": "full",
            "campaign_decision": "promote",
            "verified_deliveries": {"candidate": 24, "fallback": 24},
            "incumbent_comparison": {
                "matched_workpoints": 12,
                "passed": True,
                "ci95_pp": [23, 23],
            },
            "verified_activation": True,
            "additional_calls_on_resume": 0,
        }
        checkout = Path("/unpacked-fixture")
        env = {"TEST": "1"}
        stdout = StringIO()
        with patch("scripts.check_workflow_release.subprocess.run") as run:
            run.return_value = subprocess.CompletedProcess([], 0, json.dumps(valid), "")
            with redirect_stdout(stdout):
                _qualify_cycle(checkout, env)
            self.assertEqual(json.loads(stdout.getvalue()), valid)
            run.assert_called_once_with(
                [sys.executable, "-m", "scripts.verify_qualification_cycle", "--full"],
                cwd=checkout,
                env=env,
                capture_output=True,
                text=True,
                timeout=720,
            )
            for bad in (
                {"scope": "unexpected"},
                {"verified_deliveries": {"candidate": 23, "fallback": 24}},
                {
                    "incumbent_comparison": {
                        **valid["incumbent_comparison"],
                        "matched_workpoints": 11,
                    }
                },
                {
                    "incumbent_comparison": {
                        **valid["incumbent_comparison"],
                        "passed": False,
                    }
                },
                {
                    "incumbent_comparison": {
                        **valid["incumbent_comparison"],
                        "ci95_pp": [0, 23],
                    }
                },
                {"verified_activation": False},
                {"additional_calls_on_resume": 1},
            ):
                with (
                    self.subTest(bad=bad),
                    self.assertRaisesRegex(ValueError, "summary"),
                ):
                    run.return_value.stdout = json.dumps({**valid, **bad})
                    _qualify_cycle(checkout, env)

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
                    "docs/studio/prestudy.html",
                    "docs/studio/lead-demo.html",
                    "docs/research-v4.md",
                    "docs/workflow-4.1.md",
                    "docs/diagrams/research-evidence-loop.svg",
                    "docs/diagrams/research-evidence-loop.mmd",
                    "docs/studio/research-v4.html",
                    "docs/studio/research-v4-studio.html",
                    "docs/studio/research-deep.html",
                    "docs/diagrams/research-v4.svg",
                    "docs/diagrams/research-v4.mmd",
                    "docs/diagrams/research-v4-architecture.svg",
                    "docs/diagrams/research-v4-architecture.mmd",
                    "examples/workflow/matf-research-v4.json",
                    "examples/workflow/matf-research-deep.json",
                    "examples/workflow/research-cycle.json",
                    "scripts/research_v4_demo.py",
                    "scripts/verify_qualification_cycle.py",
                    "ispopt/workflow/science.py",
                    "ispopt/workflow/science_worker.py",
                    "ispopt/workflow/intervention.py",
                    "ispopt/workflow/development_panel.py",
                    "ispopt/workflow/attribution.py",
                    "ispopt/workflow/research_depth.py",
                    "ispopt/workflow/research_lineage.py",
                    "ispopt/workflow/research_memory.py",
                    "ispopt/workflow/strategy_comparison.py",
                    "ispopt/workflow/strategy_replay.py",
                    "ispopt/workflow/evolution.py",
                    "ispopt/workflow/campaign.py",
                    "ispopt/workflow/cycle.py",
                    "tests/test_workflow_science.py",
                    "tests/test_workflow_intervention.py",
                    "tests/test_workflow_attribution.py",
                    "tests/test_workflow_lead_comparison.py",
                    "tests/test_workflow_evolution.py",
                    "tests/test_workflow_campaign.py",
                    "tests/test_workflow_cycle_positive.py",
                    "tests/test_workflow_development_panel.py",
                    "tests/test_workflow_panel_integration.py",
                    "tests/test_workflow_pilot_roles.py",
                    "tests/test_workflow_research_depth.py",
                    "tests/test_workflow_research_lineage.py",
                    "tests/test_workflow_research_memory.py",
                    "tests/test_workflow_strategy_comparison.py",
                    "tests/test_workflow_research_v4_demo.py",
                    "docs/studio/lead-research.html",
                    "docs/lead-research.md",
                    "docs/diagrams/lead-research.svg",
                    "docs/diagrams/lead-research.mmd",
                    "ispopt/workflow/lead.py",
                    "ispopt/workflow/lead_evidence.py",
                    "ispopt/workflow/lab_probe.py",
                    "ispopt/workflow/lab_program.py",
                    "ispopt/workflow/lab_experiment.py",
                    "tests/test_workflow_offline.py",
                    "tests/test_workflow_lab_program.py",
                    "tests/test_workflow_lab_experiment.py",
                    "examples/workflow/matf-lead-research.json",
                    "examples/workflow/lead_demo_adapter.py",
                    "scripts/lead_demo.py",
                    "tests/test_workflow_lead.py",
                    "tests/test_workflow_lead_delivery.py",
                    "tests/test_workflow_lab_probe.py",
                    "docs/studio/workflow-v2.html",
                    "docs/studio/preview.png",
                    "docs/studio/quality.png",
                    "docs/studio/autonomy.png",
                    "docs/autonomous-workflow.md",
                    "docs/autonomy-validation.md",
                    "docs/autonomy-comparison.md",
                    "docs/algorithm-research.md",
                    "docs/ip-research.md",
                    "docs/diagrams/ip-research.mmd",
                    "docs/diagrams/ip-research.svg",
                    "examples/workflow/matf-deep-research.json",
                    "examples/workflow/matf-prestudy.json",
                    "examples/workflow/matf-research.json",
                    "examples/workflow/research/graph.json",
                    "examples/workflow/research/objective.json",
                    "examples/workflow/research/trace.json",
                    "ispopt/workflow/research.py",
                    "ispopt/workflow/research_cli.py",
                    "ispopt/workflow/prestudy.py",
                    "ispopt/workflow/study_evidence.py",
                    "ispopt/workflow/theory.py",
                    "ispopt/workflow/theory_check.py",
                    "ispopt/workflow/distinguish.py",
                    "ispopt/workflow/foundation.py",
                    "ispopt/workflow/investigation.py",
                    "ispopt/workflow/investigation_evidence.py",
                    "ispopt/workflow/oracle.py",
                    "ispopt/workflow/research_notebook.py",
                    "tests/test_workflow_deep_delivery.py",
                    "tests/test_workflow_distinguish.py",
                    "tests/test_workflow_foundation.py",
                    "tests/test_workflow_investigation.py",
                    "tests/test_workflow_investigation_evidence.py",
                    "tests/test_workflow_oracle.py",
                    "tests/test_workflow_research_notebook.py",
                    "tests/test_workflow_prestudy.py",
                    "tests/test_workflow_prestudy_delivery.py",
                    "tests/test_workflow_study_evidence.py",
                    "tests/test_workflow_theory.py",
                    "tests/test_workflow_theory_check.py",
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
                    "prestudy.html",
                    "research-deep.html",
                    "preview.png",
                    "quality.png",
                    "autonomy.png",
                    "workflow-v2.html",
                ):
                    path = Path("docs/studio", relative)
                    self.assertEqual(
                        bundle.read(prefix + path.as_posix()), path.read_bytes()
                    )
                deep_example = bundle.read(
                    prefix + "docs/studio/research-deep.html"
                ).decode()
                self.assertIn('aria-label="合成软件验证"', deep_example)
                self.assertIn('"defaultGroup":"system-01"', deep_example)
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
                prestudy_html = bundle.read(
                    prefix + "docs/studio/prestudy.html"
                ).decode()
                embedded = re.search(
                    r'<script type="application/json" id="studio-data">(.*?)</script>',
                    prestudy_html,
                    re.DOTALL,
                )
                self.assertIsNotNone(embedded)
                prestudy = json.loads(embedded[1])
                self.assertEqual(html_document(prestudy, templates), prestudy_html)
                (prestudy_case,) = prestudy["cases"]
                self.assertEqual(prestudy_case["intent"], "smoke")
                self.assertIn("脚本流程验收", prestudy_case["title"])
                (investigation,) = prestudy_case["autonomy"]["investigation"][
                    "single-01"
                ]
                self.assertEqual(investigation["selected"], ["d1"])
                self.assertEqual(
                    [step["status"] for step in investigation["steps"]],
                    [
                        "understood",
                        "modeled",
                        "challenged",
                        "invented",
                        "information_loss",
                        "supported",
                        "information_loss",
                        "concluded",
                    ],
                )
                self.assertEqual(
                    prestudy_case["evidence"]["trace"]["investigation"]["single-01"],
                    [investigation],
                )
                self.assertNotIn("PRESTUDY_", prestudy_html)
                self.assertNotIn("DEEP_FIXTURE_", prestudy_html)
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
            self.assertEqual(version.stdout.strip(), "ispopt.workflow 4.1.0")
            qualification_help = subprocess.run(
                [sys.executable, "-m", "scripts.verify_qualification_cycle", "--help"],
                cwd=expanded,
                env=env,
                capture_output=True,
                text=True,
                timeout=10,
            )
            self.assertEqual(
                qualification_help.returncode, 0, qualification_help.stderr
            )
            self.assertIn("--check-one", qualification_help.stdout)
            self.assertIn("--full", qualification_help.stdout)
            self.assertIn("--studio-output", qualification_help.stdout)
            for command in (
                "scaffold",
                "doctor",
                "prepare",
                "auto",
                "inspect",
                "verify",
                "research",
                "study",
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
