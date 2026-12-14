"""Exercise workflow orchestration with a tiny trusted evaluator and no model calls."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from ispopt.explore.engine import fingerprint
from ispopt.workflow.experiment import Experiment

ROOT = Path(__file__).resolve().parents[1]
ASSET = {
    "original": "original.json",
    "iq": "test.txt",
    "train": "test.txt",
    "development": "test.txt",
    "holdout": "test.txt",
    "quality": "test.txt",
    "area_tool": "test.txt",
}
GRAPH = {
    "version": 1,
    "nodes": [
        {"id": "out", "level": 0, "body": "return p[0];", "bits": 10, "inputs": []}
    ],
    "output": "out",
}

ADAPTER = """
import json


def create_adapter(config, project_dir):
    class Adapter:
        name = "work-test"
        objective = {"description": "Test a distinct improvement and an independent fallback."}

        def identity(self):
            return {"fixture_evaluator": 1}

        def baseline(self):
            graph = json.loads((project_dir / config["assets"]["original"]).read_text())
            return graph, self.evaluate(graph)

        def normalize(self, graph):
            if graph["nodes"][0]["bits"] not in {10, 8, 6}:
                raise ValueError("fixture bits are invalid")
            return graph

        def evaluate(self, graph):
            bits = graph["nodes"][0]["bits"]
            return {
                "passes": True, "exact": True, "cost": bits * 10,
                "error": {"mae": 0, "p99": 0, "max": 0},
                "diagnostics": {
                    "resource_components": {"memory": bits * 10},
                    "counterexamples": [{"marker": "system-only-evidence"}],
                }
            }

        def audit(self, graph, seed):
            with (project_dir / "audit-calls.log").open("a") as log:
                log.write(str(seed) + "\\n")
            bits = graph["nodes"][0]["bits"] if graph else 10
            return {
                "passes": bits > 6, "exact": bits > 6, "cost": bits * 10,
                "error": {"mae": 0 if bits > 6 else 1, "p99": 0 if bits > 6 else 7, "max": 0 if bits > 6 else 9},
            }, 12

    return Adapter()
"""

PROVIDER = """
import json
import sys

request = json.load(sys.stdin)
assert "holdout" not in request["context"] and "holdout_commitment" not in request["context"]
assert "system-only-evidence" in json.dumps(request)
parent = request["context"]["baseline"]["id"]
print(json.dumps({"candidates": [{
    "parent": parent,
    "hypothesis": "PRIVATE HYPOTHESIS",
    "edits": [{"op": "patch_node", "id": "out", "changes": {"bits": 6}}],
}]}))
"""


class WorkflowCase(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.run_path = self.root / "run"
        self.project_path = self.root / "project.json"
        self.provider_path = self.root / "provider.py"
        self.config = {
            "version": 1,
            "mode": "comparison",
            "intent": "smoke",
            "adapter": "trusted:adapter.py:create_adapter",
            "assets": ASSET,
            "strategy": "released",
            "budget": {"rounds": 1, "batch": 1, "repeats": 1},
            "selection": "exact-preferred",
        }
        self.write_fixture()

    def write_fixture(self):
        (self.root / "adapter.py").write_text(ADAPTER)
        (self.root / "test.txt").write_text("private working fixture")
        (self.root / "original.json").write_text(json.dumps(GRAPH))
        self.project_path.write_text(json.dumps(self.config))
        self.provider_path.write_text(PROVIDER)

    def cli(self, command, *args, provider_args=None, good=True):
        env = os.environ.copy()
        env.pop("ISPOPT_PROVIDER_COMMAND", None)
        if provider_args:
            env["ISPOPT_PROVIDER_COMMAND"] = json.dumps(provider_args)
        outcome = subprocess.run(
            [
                sys.executable,
                "-m",
                "ispopt.workflow",
                command,
                str(self.run_path),
                *map(str, args),
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=30,
            env=env,
            check=False,
        )
        if not good:
            self.assertEqual(outcome.returncode, 2, outcome.stderr or outcome.stdout)
            return outcome.stderr or outcome.stdout
        self.assertEqual(outcome.returncode, 0, outcome.stderr or outcome.stdout)
        return json.loads(outcome.stdout)

    def test_comparison_budget_neutral_feedback_shared_audit_and_fallback(self):
        self.assertIn(
            "--trust-local-adapter", self.cli("init", self.project_path, good=False)
        )
        self.assertFalse(self.run_path.exists())
        state = self.cli("init", self.project_path, "--trust-local-adapter")
        self.assertEqual(
            [group["id"] for group in state["groups"]], ["direct-01", "system-01"]
        )
        self.assertIn("select --group", self.cli("ask", good=False))
        self.assertIn("frozen budget", self.cli("lock", good=False))
        self.assertIn("lock every group", self.cli("audit", good=False))

        group_dir = self.run_path / "groups"
        for path in group_dir.iterdir():
            self.assertFalse((path / ".holdout.seed").exists())
        request = self.cli("ask", "--group", "direct-01")
        self.assertEqual(request["plan"], {})
        self.assertNotIn("system-only-evidence", json.dumps(request))
        proposal = self.root / "proposal.json"
        proposal.write_text(
            json.dumps(
                {
                    "candidates": [
                        {
                            "parent": "original",
                            "hypothesis": "PRIVATE HYPOTHESIS",
                            "edits": [
                                {
                                    "op": "patch_node",
                                    "id": "out",
                                    "changes": {"bits": 8},
                                }
                            ],
                        }
                    ]
                }
            )
        )
        submitted = self.cli("tell", proposal, "--group", "direct-01")
        self.assertNotIn("diagnostics", submitted["attempts"][0]["evaluation"])
        self.assertEqual(submitted["attempts"][0]["evaluation"]["cost"], 80)
        self.assertIn("frozen budget", self.cli("lock", good=False))

        automatic = self.cli(
            "run",
            "--provider",
            "local",
            "--group",
            "system-01",
            provider_args=[sys.executable, str(self.provider_path)],
        )
        self.assertEqual(automatic["status"]["attempted_slots"], 1)
        self.assertEqual(self.cli("lock")["phase"], "locked")
        self.assertIn(
            "closed to search", self.cli("ask", "--group", "direct-01", good=False)
        )
        self.assertEqual(self.cli("audit")["phase"], "audited")
        self.assertEqual(self.cli("audit")["phase"], "audited")

        seeds = (self.root / "audit-calls.log").read_text().splitlines()
        self.assertEqual(len(seeds), 2)
        self.assertEqual(seeds[0], seeds[1])
        for group, expected in (("direct-01", "c001"), ("system-01", "original")):
            path = group_dir / group
            audit = json.loads((path / "audit.json").read_text())
            self.assertEqual(audit["retained"], expected)
            self.assertFalse((path / ".holdout.seed").exists())

    def test_frozen_asset_change_does_not_execute_adapter_or_open_search(self):
        self.cli("init", self.project_path, "--trust-local-adapter")
        (self.root / "test.txt").write_text("changed area or data")
        self.assertIn(
            "frozen project", self.cli("ask", "--group", "system-01", good=False)
        )
        self.assertEqual(self.cli("status")["phase"], "search")
        self.assertFalse((self.root / "audit-calls.log").exists())

    def test_new_run_draw_and_resuming_an_interrupted_audit(self):
        self.config["mode"] = "single"
        self.write_fixture()
        experiment = Experiment(self.run_path)
        experiment.init(self.project_path, trust_plugin=True)
        experiment.search("ask", None)
        experiment.search("tell", None, {"candidates": []})
        experiment.lock()

        child = self.run_path / "groups" / "single-01"
        state_path = child / "state.json"
        state = json.loads(state_path.read_text())
        state["audit"] = {"status": "running"}
        state_path.write_text(json.dumps(state))
        (child / ".holdout.seed").write_text("stale")
        experiment.audit()
        audit = json.loads((child / "audit.json").read_text())
        self.assertEqual(audit["status"], "interrupted")
        self.assertEqual(audit["retained"], "original")
        self.assertFalse((child / ".holdout.seed").exists())
        self.assertFalse((self.root / "audit-calls.log").exists())

        another = self.root / "another"
        Experiment(another).init(self.project_path, trust_plugin=True)
        metadata = json.loads((another / "experiment.json").read_text())
        first = json.loads((self.run_path / "experiment.json").read_text())
        self.assertNotEqual(metadata["commitment"], first["commitment"])
        self.assertEqual(metadata["protocol_hash"], first["protocol_hash"])
        self.assertEqual(state["baseline"]["hash"], fingerprint(GRAPH))


if __name__ == "__main__":
    unittest.main()
