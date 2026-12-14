"""End-to-end MATF loop with a deterministic local proposal command."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
STUB = """\
import json
from pathlib import Path
import sys

request = json.load(sys.stdin)
context = request["context"]
assert {"context", "plan", "slots", "response_schema"} <= set(request)
assert "holdout" not in json.dumps(context).lower()
assert request["slots"] == 2
with Path(sys.argv[1]).open("a") as log:
    log.write(json.dumps(request) + "\\n")

round_number = context["round"]
if round_number == 1:
    candidates = [
        {
            "parent": "original",
            "hypothesis": "Recompute fine spatial motion to remove the materialized frame.",
            "edits": [{"op": "patch_node", "id": "spatial_motion_0", "changes": {"storage": "inline"}}],
        },
        {
            "parent": "original",
            "hypothesis": "Submitting the public graph tests structural deduplication.",
            "graph": context["baseline"]["graph"],
        },
    ]
elif round_number == 2:
    scored, duplicate = context["history"]
    assert scored["id"] == "c001" and scored["category"] == "exact"
    assert scored["evaluation"]["cost"] < context["baseline"]["evaluation"]["cost"]
    assert scored["evaluation"]["diagnostics"]["resource_components"]["memory"] > 0
    assert duplicate["category"] == "duplicate"
    assert "c001" in {row["id"] for row in context["parents"]}
    candidates = [
        {
            "parent": "c001",
            "hypothesis": "Measure coarse history line buffering after fine-motion recomputation.",
            "edits": [{"op": "patch_node", "id": "history_2", "changes": {"storage": "line"}}],
        },
        {
            "parent": "c003",
            "hypothesis": "A sibling from the current batch must not be an available parent.",
            "edits": [{"op": "patch_node", "id": "history_2", "changes": {"storage": "inline"}}],
        },
    ]
else:
    assert round_number == 3
    print("invalid model output")
    sys.exit(0)
print(json.dumps({"candidates": candidates}))
"""


@unittest.skipUnless(shutil.which("clang++"), "MATF integration needs clang++")
class ExploreCliCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        self.run_dir = self.work / "run"

    def cli(self, command, *args, provider_argv=None):
        env = os.environ.copy()
        env.pop("ISPOPT_PROVIDER_COMMAND", None)
        env["ISPOPT_PROVIDER_TIMEOUT"] = "10"
        if provider_argv is not None:
            env["ISPOPT_PROVIDER_COMMAND"] = json.dumps(provider_argv)
        return subprocess.run(
            [sys.executable, "-m", "ispopt.explore", command, str(self.run_dir), *args],
            cwd=ROOT,
            env=env,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )

    def result(self, command, *args, **kwargs):
        proc = self.cli(command, *args, **kwargs)
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout[-3000:])
        return json.loads(proc.stdout)

    def test_autonomous_matf_budget_and_recovery(self):
        initialized = self.result(
            "init", "--task", "matf-arch", "--rounds", "3", "--batch", "2"
        )
        self.assertGreater(initialized["baseline_cost"], 0)
        self.assertEqual(initialized["remaining_slots"], 6)
        self.assertNotEqual(self.cli("audit").returncode, 0)
        initial_request = self.result("ask")

        fail = [sys.executable, "-c", "raise SystemExit(7)"]
        failure = self.cli("run", "--provider", "local", provider_argv=fail)
        self.assertIn("status 7", failure.stdout + failure.stderr)
        status = self.result("status")
        self.assertEqual(status["phase"], "awaiting_proposal")
        self.assertEqual(status["attempted_slots"], 0)
        self.assertEqual(self.result("ask"), initial_request)
        self.assertNotEqual(self.cli("lock").returncode, 0)

        transcript = self.work / "requests.jsonl"
        stub = self.work / "fixture.py"
        stub.write_text(STUB, encoding="utf-8")
        argv = [sys.executable, str(stub), str(transcript)]
        automatic = self.result("run", "--provider", "local", provider_argv=argv)
        self.assertEqual(automatic["status"]["attempted_slots"], 6)
        self.assertEqual(automatic["status"]["remaining_slots"], 0)
        self.assertEqual(automatic["status"]["completed_rounds"], 3)
        a, b, malformed = automatic["rounds"]
        self.assertEqual([r["category"] for r in a["attempts"]], ["exact", "duplicate"])
        self.assertEqual(a["attempts"][1]["duplicate_of"], "original")
        self.assertEqual([r["category"] for r in b["attempts"]], ["exact", "invalid"])
        self.assertEqual(b["attempts"][0]["parent"], "c001")
        self.assertEqual(
            [r["category"] for r in malformed["attempts"]], ["invalid", "invalid"]
        )
        recorded = [json.loads(line) for line in transcript.read_text().splitlines()]
        self.assertEqual(recorded[0], initial_request)
        self.assertEqual([req["context"]["round"] for req in recorded], [1, 2, 3])

        exhausted = self.result("run", "--provider", "local", provider_argv=fail)
        self.assertEqual(exhausted["rounds"], [])
        self.assertNotEqual(self.cli("ask").returncode, 0)
        locked = self.result("lock")
        self.assertIn(locked["id"], {"c001", "c003"})
        self.assertLess(locked["cost"], initialized["baseline_cost"])
        self.assertNotEqual(self.cli("ask").returncode, 0)

        audit = self.result("audit")
        self.assertEqual(audit["locked"], locked)
        self.assertEqual(audit["seed_commitment"], initialized["holdout_commitment"])
        self.assertEqual(audit["retained"], locked["id"])
        self.assertEqual(self.result("audit"), audit)
        report_path = self.work / "report.md"
        result = self.cli(
            "report", "--format", "markdown", "--output", str(report_path)
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(locked["id"], report_path.read_text())


if __name__ == "__main__":
    unittest.main()
