"""Run the public point-kernel example with the real compiler and workflow."""

import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from ispopt.workflow.project import Project


ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples" / "workflow"


@unittest.skipUnless(shutil.which("clang++"), "the native example requires clang++")
class PointWorkflowTests(unittest.TestCase):
    def test_compiled_reference_and_negative_quality_example(self):
        adapter = Project.load(EXAMPLE / "project.json").load_adapter(trust_plugin=True)
        with patch(
            "runpy.run_path", side_effect=AssertionError("holdout opened before audit")
        ):
            original, baseline = adapter.baseline()
            self.assertTrue(baseline["exact"])
            self.assertGreater(baseline["cost"], 0)
            original["nodes"][0]["body"] = "return 0;"
            bad = adapter.evaluate(original)
            self.assertFalse(bad["passes"])
            self.assertGreater(bad["error"]["max"], 0)
            original["nodes"][0]["body"] = "return p[1];"
            with self.assertRaises(ValueError):
                adapter.normalize(original)

    def test_single_and_comparison_through_cli_export(self):
        for mode, expected_groups in [
            ("single", ["single-01"]),
            ("comparison", ["direct-01", "system-01"]),
        ]:
            with self.subTest(mode=mode), TemporaryDirectory() as work:
                directory = Path(work) / "run"
                process = subprocess.run(
                    ["bash", str(EXAMPLE / "smoke.sh"), str(directory), mode],
                    cwd=ROOT,
                    text=True,
                    capture_output=True,
                    timeout=120,
                )
                self.assertEqual(0, process.returncode, process.stderr)
                exported = directory.with_name("run-export")
                payload = (exported / "summary.json").read_text()
                summary = json.loads(payload)
                self.assertEqual("smoke", summary["intent"])
                self.assertEqual("audited", summary["phase"])
                self.assertEqual(
                    expected_groups, [group["id"] for group in summary["groups"]]
                )
                for group in summary["groups"]:
                    self.assertEqual(2, group["attempted"])
                    acceptance = group["acceptance"]
                    self.assertLess(acceptance["cost"], group["baseline_cost"])
                    self.assertEqual(
                        acceptance["cost"],
                        acceptance["evaluation"]["resources"]["logic"],
                    )
                    self.assertEqual(256, acceptance["sample_count"])
                    self.assertEqual("samples", acceptance["sample_unit"])
                    self.assertTrue(acceptance["evaluation"]["exact"])
                    self.assertFalse(acceptance["fallback"])
                if mode == "comparison":
                    direct, system = (
                        group["acceptance"] for group in summary["groups"]
                    )
                    self.assertEqual(
                        direct["seed_commitment"], system["seed_commitment"]
                    )
                    self.assertEqual(direct["cost"], system["cost"])
                for private_detail in (
                    "int signal",
                    "p[0]",
                    "golden output",
                    str(EXAMPLE),
                ):
                    self.assertNotIn(private_detail, payload)
                self.assertIn(
                    "prewritten proposals", (exported / "report.md").read_text()
                )
