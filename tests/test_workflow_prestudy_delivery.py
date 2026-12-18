"""Exercise the managed prestudy and delivery without external evaluators or models."""

from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from test_workflow_isolated_delivery import ADAPTER
from test_workflow_research_delivery import ADAPTER_EXTENSION, TRACE_SECRETS


BRIEF = "仅查看合成双帧行为说明，保留静止边缘和切场响应。"
SOURCE = "return p[0];"
IDEAS = [
    {
        "id": "r1",
        "principle": "PRESTUDY_IDENTITY compare the current signal directly",
        "assumption": "PRESTUDY_ASSUMPTION the original rule is the identity",
        "eliminated_work": "PRESTUDY_WORK reuse the current input",
        "counterexample": "PRESTUDY_SCENARIO challenge with a changing input",
    },
    {
        "id": "r2",
        "principle": "PRESTUDY_CONSTANT replace the original result with zero",
        "assumption": "PRESTUDY_ZERO all original results are zero",
        "eliminated_work": "PRESTUDY_UNUSED skip every input read",
        "counterexample": "PRESTUDY_NONZERO try a nonzero input",
    },
]
REVIEWS = [
    {
        "id": idea["id"],
        "verdict": "advance",
        "reason": "PRESTUDY_REASON test the oracle against the proposed expression",
        "claim": {
            "variables": {"x": [0, 3]},
            "reference": "x",
            "alternative": alternative,
            "tolerance": 0,
        },
    }
    for idea, alternative in zip(IDEAS, ("x + 0", "0"))
]

PROVIDER = """
import json
import os
from pathlib import Path
import signal
import sys

request = json.load(sys.stdin)
folder = Path(__file__).parent
with (folder / "calls.log").open("a") as log:
    log.write(json.dumps(request) + "\\n")

phase = request.get("phase")
step = phase or "candidate"
if phase == "investigate":
    step = f"investigate-{len(request['context']['investigation']['steps']) + 1}"
interrupt = folder / f"interrupt-{step}"
if interrupt.exists():
    interrupt.unlink()
    os.kill(os.getppid(), signal.SIGINT)
    sys.exit(42)

if phase is not None:
    print((folder / f"{step}.json").read_text())
    sys.exit(0)

assert request["context"]["round"] == 1
assert request["slots"] == 2
advisory = request["context"].get("prestudy")
candidates = []
for body, exact, delta in [
    ("return p[0] + 0;", True, -20),
    ("return p[0] / 2;", False, -70),
]:
    candidates.append({
        "parent": "original",
        "hypothesis": "fixed arithmetic candidate for the delivery fixture",
        "design": {
            "version": 1, "structure_family": "arithmetic",
            "affected_paths": [["point"]],
            "expected_delta": {"logic": delta, "memory": None, "traffic": None, "total": delta},
            "preserved_invariants": ["interface", "sample_exact"] if exact else ["interface"],
            "falsifier": {"metric": "total_delta", "op": "ge", "threshold": -10},
        },
        "graph": {"version": 1, "output": "point", "nodes": [{"id": "point", "body": body}]},
    })
    if exact and advisory:
        candidates[-1]["inquiry"] = {
            "relation": "new",
            "sources": [],
            "principle": advisory["ideas"][0]["principle"],
            "assumption": "The point fixture's original output equals the input.",
            "counterexample": "A point with unequal original output and input would refute the route.",
        }
json.dump({"candidates": candidates}, sys.stdout)
"""


class PrestudyDeliveryFixture:
    def setUp(self):
        temporary = TemporaryDirectory(prefix="prestudy-delivery-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.run_dir = self.root / "run"
        self.delivery = self.root / "run-delivery"
        self.calls = self.root / "calls.log"
        self.project = self.root / "owner"
        self.project.mkdir()
        (self.project / "adapter.py").write_text(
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
            (self.project / assets[role]).write_text(value)
        self.manifest = self.project / "project.json"
        self.config = {
            "version": 1,
            "mode": "single",
            "intent": "smoke",
            "adapter": "trusted:adapter.py:create",
            "assets": assets,
            "strategy": "research",
            "budget": {"rounds": 1, "batch": 2, "repeats": 1},
            "selection": "exact-preferred",
        }
        provider = self.root / "provider.py"
        provider.write_text(PROVIDER)
        self.env = {
            key: value
            for key, value in os.environ.items()
            if not key.startswith("ISPOPT_")
        }
        self.env["ISPOPT_PROVIDER_COMMAND"] = json.dumps(
            [sys.executable, str(provider)]
        )

    def cli(self, *args, returncode=0):
        result = subprocess.run(
            [sys.executable, "-m", "ispopt.workflow", *map(str, args)],
            env=self.env,
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(result.returncode, returncode, result.stderr or result.stdout)
        return json.loads(result.stdout or result.stderr)

    def prepare(self, *, prestudy=True):
        if prestudy:
            self.config["prestudy"] = {"version": 1, "maxCalls": 2, "brief": BRIEF}
        self.manifest.write_text(json.dumps(self.config))
        task = self.cli(
            "prepare",
            self.run_dir,
            self.manifest,
            "--provider",
            "local",
            "--trust-local-adapter",
            "--isolation",
            "process",
        )
        self.assertFalse(self.calls.exists())
        return task

    def set_response(self, phase, response):
        (self.root / f"{phase}.json").write_text(json.dumps(response))

    def requests(self):
        return [json.loads(line) for line in self.calls.read_text().splitlines()]

    def verify(self, result):
        self.assertEqual(result["execution"], "delivered")
        pin = sha256((self.delivery / "SHA256SUMS").read_bytes()).hexdigest()
        self.assertEqual(result["sha256sums_sha256"], pin)
        verify = self.cli("verify", self.delivery, "--expected-sha256", pin)
        self.assertTrue(verify["passed"], verify["errors"])
        (checked_group,) = verify["groups"]
        self.assertEqual(checked_group["acceptance"], "passed")
        self.assertEqual(checked_group["effective_cost"], 80)
        summary = json.loads((self.delivery / "summary.json").read_text())
        (group,) = summary["groups"]
        self.assertEqual(group["lock"]["id"], "c001")
        self.assertEqual(group["acceptance"]["retained"], "c001")
        nodes = json.loads((self.delivery / "nodes.json").read_text())
        self.assertEqual(len(nodes["trace"]["slots"]), 2)


class PrestudyDeliveryTests(PrestudyDeliveryFixture, unittest.TestCase):
    def test_research_strategy_without_prestudy_keeps_one_candidate_request(self):
        self.prepare(prestudy=False)
        result = self.cli("auto", self.run_dir)
        self.verify(result)
        (request,) = self.requests()
        self.assertNotIn("phase", request)
        self.assertNotIn("prestudy", request["context"])
        self.assertEqual(request["slots"], 2)

    def test_prestudy_is_scoped_and_survives_interruption_before_candidate_response(
        self,
    ):
        self.set_response("behavior", {"ideas": IDEAS})
        self.set_response("critique", {"reviews": REVIEWS})
        (self.root / "interrupt-candidate").touch()

        task = self.prepare()
        self.assertEqual(
            task["prestudy"],
            {
                "version": 1,
                "maxCalls": 2,
                "briefHash": sha256(BRIEF.encode()).hexdigest(),
            },
        )
        checkpoint = self.cli("auto", self.run_dir, returncode=2)
        self.assertEqual(checkpoint["reason"], "interrupted")
        behavior, critique, interrupted_candidate = self.requests()
        self.assertEqual(
            [behavior["phase"], critique["phase"]], ["behavior", "critique"]
        )
        self.assertEqual(
            behavior["context"],
            {
                "behavior_brief": BRIEF,
                "output_error_limits": {"mae": 1, "p99": 2, "max": 3},
            },
        )
        for private in (SOURCE, '"point"', str(self.root), *TRACE_SECRETS):
            self.assertNotIn(private, json.dumps(behavior))
        self.assertEqual(critique["context"]["ideas"], IDEAS)
        (original,) = critique["context"]["original_graph"]["nodes"]
        self.assertEqual(original, {"id": "point", "body": SOURCE})
        self.assertIn(
            "refute every supplied idea", critique["plan"]["model_instructions"]
        )
        self.assertEqual(
            critique["response_schema"]["properties"]["reviews"]["minItems"], 2
        )
        for request in (behavior, critique, interrupted_candidate):
            request_text = json.dumps(request)
            for private in (*TRACE_SECRETS, "PRIVATE_SYNTHETIC_", "holdout_commitment"):
                self.assertNotIn(private, request_text)

        result = self.cli("auto", self.run_dir)
        self.verify(result)
        requests = self.requests()
        self.assertEqual(requests[:3], [behavior, critique, interrupted_candidate])
        self.assertEqual(len(requests), 4)
        candidate = requests[-1]
        for request in (interrupted_candidate, candidate):
            self.assertNotIn("phase", request)
            self.assertEqual(request["slots"], 2)
            advisory = request["context"]["prestudy"]
            self.assertEqual(advisory["selected"], ["r1"])
            self.assertEqual(advisory["ideas"], [IDEAS[0]])
            self.assertNotIn("PRESTUDY_", json.dumps(request["plan"]["prestudy"]))

        study = self.cli("study", self.run_dir)["groups"]["single-01"]
        self.assertEqual(study["status"], "ready")
        self.assertEqual(study["calls"], 2)
        self.assertEqual(study["selected"], ["r1"])
        self.assertNotIn("PRESTUDY_", json.dumps(study))
        routes = {route["id"]: route for route in study["routes"]}
        self.assertEqual(routes["r2"]["status"], "contradicted")
        self.assertEqual(routes["r2"]["check"]["status"], "counterexample")
        private = self.cli("study", self.run_dir, "--private")["groups"]["single-01"]
        self.assertEqual(private["ideas"], IDEAS)
        self.assertEqual(private["reviews"], REVIEWS)

        nodes = json.loads((self.delivery / "nodes.json").read_text())
        studio = json.loads((self.delivery / "studio.json").read_text())["cases"][0]
        self.assertEqual(nodes["trace"]["prestudy"]["single-01"], study)
        self.assertEqual(studio["autonomy"]["prestudy"]["single-01"], study)
        for rows in (nodes["trace"]["slots"], studio["groups"][0]["attempts"]):
            first, second = rows
            self.assertEqual(first["id"], "c001")
            self.assertEqual(first["prestudyRoute"], "r1")
            self.assertNotIn("prestudyRoute", second)
        self.assertTrue(
            {"N4/single-01/prestudy/behavior", "N4/single-01/prestudy/critique"}
            <= {node["nodeId"] for node in nodes["nodes"]}
        )

        self.assertEqual(self.cli("auto", self.run_dir), result)
        self.assertEqual(self.requests(), requests)
        for artifact in (
            self.run_dir / "autonomy.json",
            *self.delivery.iterdir(),
        ):
            self.assertNotIn(b"PRESTUDY_", artifact.read_bytes(), artifact.name)
        state = (self.run_dir / "groups/single-01/state.json").read_bytes()
        self.assertNotIn(
            b"PRESTUDY_", state.replace(IDEAS[0]["principle"].encode(), b"")
        )

        private_path = self.run_dir / "groups/single-01/prestudy-behavior.json"
        private_path.write_text('{"tampered": true}')
        broken_study = self.cli("study", self.run_dir, returncode=2)
        self.assertEqual(broken_study["error"], "prestudy_changed")
        blocked = self.cli("auto", self.run_dir, returncode=2)
        self.assertEqual(blocked["reason"], "prestudy_changed")
        self.assertEqual(self.requests(), requests)
        self.verify(result)

    def test_invalid_behavior_response_falls_back_without_spending_candidate_slots(
        self,
    ):
        self.set_response("behavior", {"ideas": [IDEAS[0]]})
        self.prepare()
        result = self.cli("auto", self.run_dir)
        self.verify(result)
        behavior, candidate = self.requests()
        self.assertEqual(behavior["phase"], "behavior")
        self.assertNotIn("phase", candidate)
        self.assertNotIn("prestudy", candidate["context"])
        self.assertEqual(candidate["slots"], 2)
        self.assertEqual(self.cli("auto", self.run_dir), result)
        self.assertEqual(self.requests(), [behavior, candidate])

    def test_interrupted_critique_is_not_repeated_on_resume(self):
        self.set_response("behavior", {"ideas": IDEAS})
        self.set_response("critique", {"reviews": REVIEWS})
        (self.root / "interrupt-critique").touch()
        self.prepare()

        interrupted = self.cli("auto", self.run_dir, returncode=2)
        self.assertEqual(interrupted["reason"], "interrupted")
        phases = self.requests()
        self.assertEqual(
            [request["phase"] for request in phases], ["behavior", "critique"]
        )
        result = self.cli("auto", self.run_dir)
        self.verify(result)
        self.assertEqual(self.requests()[:2], phases)
        (candidate,) = self.requests()[2:]
        self.assertNotIn("phase", candidate)
        self.assertNotIn("prestudy", candidate["context"])
        self.assertEqual(candidate["slots"], 2)
        study = self.cli("study", self.run_dir)["groups"]["single-01"]
        self.assertEqual(study["status"], "fallback")
        self.assertEqual(study["calls"], 2)


if __name__ == "__main__":
    unittest.main()
