"""Deliver a managed research comparison using only fixed software fixtures."""

from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from test_workflow_isolated_delivery import ADAPTER


TRACE = {
    "version": 1,
    "columns": ["fixture_a", "fixture_b", "original_output"],
    "rows": [
        [410253, -47223, -33562],
        [410253, -47228, -33557],
        [410257, -47223, -33557],
        [410257, -47228, -33562],
    ],
    "note": "PRIVATE_SYNTHETIC_TRACE",
}
TRACE_SECRETS = ("information_trace", "410253", "-47223", "-33562")


ADAPTER_EXTENSION = """
class ResearchFixture(Fixture):
    objective = {**Fixture.objective, "information_columns": TRACE["columns"]}

    def _development_blind(self):
        # Process isolation does not stage assets. The model boundary is tested
        # using the provider's exact recorded inputs.
        pass

    def evaluate(self, graph):
        result = super().evaluate(graph)
        body = graph["nodes"][0]["body"]
        diagnostics = result["diagnostics"]
        if body == "return p[0];":
            diagnostics["information_trace"] = TRACE
        elif body == "return p[0] / 2;":
            result.update(cost=30, exact=False)
            result["error"]["max"] = 1
            diagnostics["resource_components"]["logic"] = 30
        return result

    def audit(self, graph, seed):
        if not isinstance(seed, int) or self.holdout.read_text() != "PRIVATE_SYNTHETIC_AUDIT":
            raise ValueError("fixture audit input mismatch")
        if graph["nodes"][0]["body"] != "return p[0] + 0;":
            raise ValueError("audit did not receive the exact candidate")
        return self.evaluate(graph), 4

def create(config, project):
    return ResearchFixture(project)
"""
ADAPTER_EXTENSION = f"\nTRACE = {TRACE!r}\n" + ADAPTER_EXTENSION

PROVIDER = """
import json
from pathlib import Path
import sys

request = json.load(sys.stdin)
assert request["context"]["round"] == 1
assert request["slots"] == 2
with Path(__file__).with_name("calls.log").open("a") as log:
    log.write(json.dumps(request) + "\\n")

candidates = []
for body, exact, delta in [
    ("return p[0] + 0;", True, -20),
    ("return p[0] / 2;", False, -70),
]:
    candidates.append({
        "parent": "original",
        "hypothesis": "fixed synthetic proposal with unchanged interface",
        "design": {
            "version": 1, "structure_family": "arithmetic",
            "affected_paths": [["point"]],
            "expected_delta": {"logic": delta, "memory": None, "traffic": None, "total": delta},
            "preserved_invariants": ["interface", "sample_exact"] if exact else ["interface"],
            "falsifier": {"metric": "total_delta", "op": "ge", "threshold": -10},
        },
        "graph": {"version": 1, "output": "point", "nodes": [{"id": "point", "body": body}]},
    })
    if "inquiry" in request["response_schema"]["candidate"]:
        candidates[-1]["inquiry"] = {
            "relation": "new", "sources": [],
            "principle": "PRIVATE_SYNTHETIC_MECHANISM",
            "assumption": "PRIVATE_SYNTHETIC_PRECONDITION",
            "counterexample": "PRIVATE_SYNTHETIC_FALSIFIER",
        }
json.dump({"candidates": candidates}, sys.stdout)
"""


class ResearchDeliveryTests(unittest.TestCase):
    def test_managed_research_comparison_keeps_evidence_scoped(self):
        temporary = TemporaryDirectory(prefix="research-delivery-")
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name).resolve()
        project = root / "owner"
        project.mkdir()
        run = root / "run"
        delivery = root / "run-delivery"
        (project / "adapter.py").write_text(
            ADAPTER.replace("PRIVATE_FILES", "()") + ADAPTER_EXTENSION
        )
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
            assets[role] = f"{role}.txt"
            value = "PRIVATE_SYNTHETIC_AUDIT" if role == "holdout" else role
            (project / assets[role]).write_text(value)
        manifest = project / "project.json"
        manifest.write_text(
            json.dumps(
                {
                    "version": 1,
                    "mode": "comparison",
                    "intent": "smoke",
                    "adapter": "trusted:adapter.py:create",
                    "assets": assets,
                    "strategy": "research",
                    "budget": {"rounds": 1, "batch": 2, "repeats": 1},
                    "selection": "exact-preferred",
                }
            )
        )

        provider = root / "provider.py"
        provider.write_text(PROVIDER)
        env = {
            key: value
            for key, value in os.environ.items()
            if not key.startswith("ISPOPT_")
        }
        env["ISPOPT_PROVIDER_COMMAND"] = json.dumps([sys.executable, str(provider)])

        def cli(*args):
            proc = subprocess.run(
                [sys.executable, "-m", "ispopt.workflow", *map(str, args)],
                env=env,
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
            return json.loads(proc.stdout)

        call_log = root / "calls.log"
        cli(
            "prepare",
            run,
            manifest,
            "--provider",
            "local",
            "--trust-local-adapter",
            "--isolation",
            "process",
        )
        self.assertFalse(call_log.exists())
        result = cli("auto", run)
        checksum = sha256((delivery / "SHA256SUMS").read_bytes()).hexdigest()
        self.assertEqual(result["sha256sums_sha256"], checksum)
        self.assertTrue(
            cli("verify", delivery, "--expected-sha256", checksum)["passed"]
        )

        direct, system = [
            json.loads(line) for line in call_log.read_text().splitlines()
        ]
        for request in (direct, system):
            serialized = json.dumps(request)
            for secret in (*TRACE_SECRETS, "PRIVATE_SYNTHETIC_", "holdout_commitment"):
                self.assertNotIn(secret, serialized)
        for guidance in ("autonomy", "research", "information_study"):
            self.assertNotIn(f'"{guidance}"', json.dumps(direct))
        self.assertIn("autonomy", system["plan"])
        study = system["plan"]["research"]["information_study"]
        self.assertEqual(study["coverage"]["rows"], 4)
        self.assertEqual(study["exact"]["conflict"]["minimum_worst_case_error"], 3)

        summary = json.loads((delivery / "summary.json").read_text())
        self.assertTrue(summary["comparison"]["complete"])
        self.assertEqual(summary["comparison"]["pairs"][0]["winner"], "tie")
        self.assertEqual(
            [group["lock"]["id"] for group in summary["groups"]], ["c001"] * 2
        )
        self.assertEqual(
            [group["acceptance"]["retained"] for group in summary["groups"]],
            ["c001"] * 2,
        )

        studio = json.loads((delivery / "studio.json").read_text())["cases"][0]
        self.assertEqual(studio["autonomy"]["execution"], "delivered")
        groups = {group["id"]: group for group in studio["groups"]}
        self.assertEqual(groups["direct-01"]["strategy"], "direct")
        self.assertEqual(groups["system-01"]["strategy"], "research")
        inquiry_graph = groups["system-01"]["research"]["inquiry_graph"]
        self.assertEqual(
            [(n["id"], n["relation"], n["status"]) for n in inquiry_graph["nodes"]],
            [("h001", "new", "sample_exact"), ("h002", "new", "passing")],
        )
        self.assertEqual(
            groups["system-01"]["research"]["baseline"]["information_study"][
                "coverage"
            ]["rows"],
            4,
        )
        for group in groups.values():
            costs = {attempt["id"]: attempt["cost"] for attempt in group["attempts"]}
            self.assertEqual(costs, {"c001": 80, "c002": 30})

        state = run / "groups" / "system-01" / "state.json"
        before = state.read_bytes()
        self.assertIn(b"410253", before)
        replay = cli("replay", run, "--group", "system-01")
        self.assertEqual(replay["replan_strategy"], "research")
        self.assertEqual(replay["inquiry_graph"], inquiry_graph)
        self.assertEqual(
            replay["rounds"][0]["replanned"]["research"]["information_study"], study
        )
        self.assertEqual(state.read_bytes(), before)

        for artifact in delivery.iterdir():
            for secret in (*TRACE_SECRETS, "PRIVATE_SYNTHETIC_", str(root)):
                self.assertNotIn(secret.encode(), artifact.read_bytes(), artifact.name)
        for secret in (*TRACE_SECRETS, "PRIVATE_SYNTHETIC_"):
            self.assertNotIn(secret, json.dumps(replay))


if __name__ == "__main__":
    unittest.main()
