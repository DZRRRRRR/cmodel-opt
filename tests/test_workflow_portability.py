"""Exercise the offline example from a copied project directory."""

from hashlib import sha256
import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from benchmark import resource
from ispopt.workflow.project import Project


ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples" / "workflow"


@unittest.skipUnless(shutil.which("clang++"), "the native example requires clang++")
class PortablePointWorkflowTests(unittest.TestCase):
    def test_copied_project_smoke_and_studio_export(self):
        with TemporaryDirectory() as folder:
            parent = Path(folder)
            project = Path(shutil.copytree(EXAMPLE, parent / "copied point example"))
            run = parent / "new run"
            output = parent / "studio.json"
            adapter = Project.load(project / "project.json").load_adapter(
                trust_plugin=True
            )
            fingerprint = adapter.identity()["tool_sha256"]["area_implementation"]
            self.assertEqual(
                fingerprint, sha256(Path(resource.__file__).read_bytes()).hexdigest()
            )
            subprocess.run(
                ["bash", str(EXAMPLE / "smoke.sh"), str(run), "single", project.name],
                cwd=parent,
                check=True,
                timeout=120,
                capture_output=True,
            )
            subprocess.run(
                [
                    sys.executable, "-m", "ispopt.studio",
                    "--run", str(run), "--json", str(output),
                ],
                cwd=ROOT,
                check=True,
                timeout=30,
                capture_output=True,
            )
            payload = json.loads(output.read_text(encoding="utf-8"))
            case = payload["cases"][0]
            group = case["groups"][0]
            self.assertEqual(case["phase"], "audited")
            self.assertEqual(group["audit"]["pairs"], 256)
            self.assertTrue(group["audit"]["exact"])
            self.assertLess(group["retainedCost"], case["baseline"]["cost"])
