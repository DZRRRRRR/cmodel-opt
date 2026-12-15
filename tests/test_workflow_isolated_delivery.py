"""Full native-isolation CLI delivery using only ephemeral software fixtures."""

from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest


ADAPTER = """
from pathlib import Path

class Fixture:
    name = "isolated-delivery-fixture"
    objective = {
        "graph": {"entry": "candidate(p, t)"},
        "quality_limits": {"mae": 1, "p99": 2, "max": 3},
        "cost_model": {"unit": "weighted_llvm_ir_proxy"},
        "audit_sample_unit": "samples",
        "assurance": {
            "version": 1, "developmentSamples": 6, "holdoutSamples": 4,
            "sampleUnit": "samples", "requireDesign": True,
            "regressions": [{"caseHash": "6" * 64, "metric": "p99", "limit": 1}],
            "maxRelativeCostUncertainty": 0.10,
        },
    }

    def __init__(self, project):
        self.holdout = project / "holdout.txt"
        self.private_files = PRIVATE_FILES

    def _private_blind(self):
        for file in self.private_files:
            try:
                Path(file).read_bytes()
            except OSError:
                continue
            raise ValueError("worker unexpectedly read a file in the host project or run")

    def _development_blind(self):
        self._private_blind()
        try:
            self.holdout.read_bytes()
        except OSError:
            return
        raise ValueError("development unexpectedly read the staged holdout")

    def identity(self):
        self._development_blind()
        return {"fixture": "stdlib-v1"}

    def normalize(self, graph):
        self._development_blind()
        return graph

    def baseline(self):
        graph = {"version": 1, "output": "point", "nodes": [{"id": "point", "body": "return p[0];"}]}
        return graph, self.evaluate(graph)

    def evaluate(self, graph):
        self._development_blind()
        original = graph["nodes"][0]["body"] == "return p[0];"
        cost = 100 if original else 80
        return {
            "passes": True, "exact": True, "cost": cost,
            "error": {"mae": 0, "p99": 0, "max": 0},
            "diagnostics": {
                "resource_components": {"logic": cost},
                "development_sample_count": 6,
                "regressions": {"6" * 64: 0},
                "cost_uncertainty": {"method": "sensitivity", "relative": 0.04 if original else 0.08},
            },
        }

    def audit(self, graph, seed):
        self._private_blind()
        if not isinstance(seed, int) or self.holdout.read_text() != "PRIVATE_SYNTHETIC_AUDIT":
            raise ValueError("audit did not receive the isolated holdout")
        if graph is None:
            raise ValueError("fixture audit should evaluate the candidate lock")
        # A failed independent quality gate is intentional. The result is
        # handcrafted fixture data and does not execute the graph's function.
        return {"passes": False, "exact": False, "cost": 80,
                "error": {"mae": 2, "p99": 3, "max": 4}}, 4

def create(config, project):
    return Fixture(project)
"""


PROVIDER = """
import json
from pathlib import Path
import sys

request = json.load(sys.stdin)
serialized = json.dumps(request)
assert "PRIVATE_SYNTHETIC_AUDIT" not in serialized
assert "holdout_commitment" not in serialized
assert request["context"]["round"] == 1
assert request["slots"] == 1
with Path(__file__).with_name("calls.log").open("a") as log:
    log.write("round-1\\n")
json.dump({"candidates": [{
    "parent": "original", "hypothesis": "synthetic arithmetic prediction under unchanged interface",
    "design": {
        "version": 1, "structure_family": "arithmetic",
        "affected_paths": [["point"]],
        "expected_delta": {"logic": -30, "memory": None, "traffic": None, "total": -30},
        "preserved_invariants": ["interface", "sample_exact"],
        "falsifier": {"metric": "total_delta", "op": "ge", "threshold": -25},
    },
    "graph": {"version": 1, "output": "point", "nodes": [
        {"id": "point", "body": "return p[0] + 0;"}
    ]}
}]}, sys.stdout)
"""


class IsolatedDeliveryTests(unittest.TestCase):
    def test_prepare_auto_verify_in_native_sandbox(self):
        temporary = TemporaryDirectory(prefix="isolated-delivery-")
        self.addCleanup(temporary.cleanup)
        folder = Path(temporary.name).resolve()
        project = folder / "owner"
        project.mkdir()
        run = folder / "run"
        delivery = folder / "run-delivery"
        private_group = folder / "unrelated-run" / "groups" / "system-01"
        private_group.mkdir(parents=True)
        marker = private_group / "state.json"
        marker.write_text("PRIVATE_SYNTHETIC_OTHER_GROUP")
        private = (project / "holdout.txt", run / ".holdout.seed", marker)
        source = ADAPTER.replace(
            "PRIVATE_FILES",
            repr(tuple(map(str, private))),
        )
        (project / "adapter.py").write_text(source)
        assets = {}
        for role in (
            "original",
            "iq",
            "train",
            "development",
            "holdout",
            "quality",
            "area_tool",
        ):
            filename = f"{role}.txt"
            assets[role] = filename
            value = "PRIVATE_SYNTHETIC_AUDIT" if role == "holdout" else role
            (project / filename).write_text(value)
        config = {
            "version": 1,
            "mode": "single",
            "intent": "smoke",
            "adapter": "trusted:adapter.py:create",
            "assets": assets,
            "strategy": "released",
            "budget": {"rounds": 1, "batch": 1, "repeats": 1},
            "selection": "exact-preferred",
        }
        manifest = project / "project.json"
        manifest.write_text(json.dumps(config))
        fixture = folder / "provider.py"
        fixture.write_text(PROVIDER)
        env = {
            key: value
            for key, value in os.environ.items()
            if not key.startswith("ISPOPT_")
        }
        env["ISPOPT_PROVIDER_COMMAND"] = json.dumps([sys.executable, str(fixture)])

        def cli(*args):
            return subprocess.run(
                [sys.executable, "-m", "ispopt.workflow", *map(str, args)],
                env=env,
                capture_output=True,
                text=True,
                timeout=30,
            )

        prepared = cli(
            "prepare",
            run,
            manifest,
            "--provider",
            "local",
            "--trust-local-adapter",
            "--isolation",
            "sandbox",
            "--worker-timeout",
            "8",
        )
        if prepared.returncode == 2:
            problem = json.loads(prepared.stderr)
            if problem.get("reason") == "sandbox_unavailable" and not os.environ.get(
                "ISPOPT_TEST_REQUIRE_SANDBOX"
            ):
                self.skipTest("host does not allow the native sandbox delivery path")
        self.assertEqual(prepared.returncode, 0, prepared.stderr)
        self.assertFalse((folder / "calls.log").exists())
        task = json.loads(prepared.stdout)
        self.assertEqual(task["executionPolicy"]["mode"], "sandbox")

        executed = cli("auto", run)
        self.assertEqual(executed.returncode, 0, executed.stderr)
        result = json.loads(executed.stdout)
        checker = delivery / "SHA256SUMS"
        pin = sha256(checker.read_bytes()).hexdigest()
        self.assertEqual(result["sha256sums_sha256"], pin)
        verified = cli("verify", delivery, "--expected-sha256", pin)
        report = json.loads(verified.stdout)
        self.assertEqual(verified.returncode, 0, report)
        self.assertTrue(report["passed"], report["errors"])
        gate = cli(
            "verify", delivery, "--expected-sha256", pin, "--require-improvement"
        )
        self.assertEqual(gate.returncode, 3, gate.stderr)
        missing = json.loads(gate.stdout)
        self.assertTrue(missing["valid"])
        self.assertIn("no_improvement", {row["code"] for row in missing["errors"]})
        summary = json.loads((delivery / "summary.json").read_text())
        acceptance = summary["groups"][0]["acceptance"]
        self.assertEqual(acceptance["outcome"], "failed")
        self.assertEqual(acceptance["reason_code"], "quality_failed")
        self.assertEqual(acceptance["retained"], "original")
        self.assertTrue(acceptance["fallback"])
        nodes = json.loads((delivery / "nodes.json").read_text())
        slot = nodes["trace"]["slots"][0]
        self.assertEqual(slot["design"]["expected_delta"]["total"], -30)
        self.assertEqual(slot["design"]["observed_delta"]["total"], -20)
        self.assertEqual(slot["design"]["falsifier_result"]["status"], "falsified")
        self.assertEqual(slot["checks"]["failed"], [])
        self.assertTrue(slot["checks"]["withinCostRisk"])

        audit = run / "groups/single-01/audit.json"
        before = audit.stat().st_mtime_ns, sha256(audit.read_bytes()).hexdigest()
        reopened = cli("auto", run)
        self.assertEqual(reopened.returncode, 0, reopened.stderr)
        self.assertEqual(json.loads(reopened.stdout)["sha256sums_sha256"], pin)
        self.assertEqual(
            (audit.stat().st_mtime_ns, sha256(audit.read_bytes()).hexdigest()), before
        )
        journal = json.loads((run / "autonomy.json").read_text())
        self.assertEqual(
            sum(row["kind"] == "audit_group" for row in journal["events"]), 1
        )
        self.assertEqual(
            sum(row["kind"] == "audit_recorded" for row in journal["events"]), 1
        )
        self.assertEqual((folder / "calls.log").read_text().splitlines(), ["round-1"])
        for artifact in delivery.iterdir():
            data = artifact.read_bytes()
            self.assertNotIn(b"PRIVATE_SYNTHETIC_", data)
            self.assertNotIn(str(folder).encode(), data)
        if retained_path := os.environ.get("ISPOPT_TEST_KEEP_SANDBOX_DELIVERY"):
            # Optional local handoff only. The evaluated group ledgers, adapter,
            # provider artifacts and audit seed are owned by the temporary fixture.
            root = Path(__file__).resolve().parents[1]
            runs = root / ".runs"
            target = Path(retained_path).absolute()
            self.assertEqual(target.parent.resolve(), runs)
            self.assertEqual(target.parent.absolute(), runs)
            runs.mkdir(mode=0o700, exist_ok=True)
            shutil.copytree(delivery, target)
