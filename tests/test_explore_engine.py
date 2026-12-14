import json
import tempfile
import unittest
from pathlib import Path

from ispopt.explore.engine import Engine, commit_seed


class Adapter:
    name = "toy"
    objective = {"description": "exercise ledger and quality decisions"}

    def __init__(self):
        self.dev_calls = []
        self.audit_calls = []
        self.crash = None
        self.audit_exact = True
        self.version = 1

    def identity(self):
        return {"version": self.version}

    def baseline(self):
        return {"value": 100}, self.result(100)

    def normalize(self, graph):
        if set(graph) != {"value"} or type(graph.get("value")) is not int:
            raise ValueError("invalid graph")
        return dict(graph)

    def result(self, value, audit=False):
        exact = (value >= 60) and (self.audit_exact or not audit)
        error = 0 if exact else 1
        return {
            "passes": value >= 10,
            "exact": exact,
            "cost": value,
            "error": {"mae": error, "p99": error, "max": error},
            "diagnostics": {},
        }

    def evaluate(self, graph):
        value = graph["value"]
        self.dev_calls.append(value)
        if self.crash == value:
            raise KeyboardInterrupt
        return self.result(value)

    def audit(self, graph, seed):
        self.audit_calls.append(seed)
        return self.result(graph["value"] if graph else 100, audit=True), 4


def proposal(value, parent="original"):
    return {
        "parent": parent,
        "hypothesis": "check an exploration branch",
        "graph": {"value": value},
    }


class ExploreEngine(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.adapter = Adapter()
        self.engine = Engine(
            Path(self.temp.name) / "run", self.adapter, planner=lambda context: {}
        )
        self.engine.init(2, 2)

    def tell(self, *values):
        self.engine.ask()
        return self.engine.tell({"candidates": values})

    def test_budget_dual_frontiers_and_one_time_audit(self):
        p = self.engine.ask()
        self.assertEqual(self.engine.ask(), p)
        seed = (self.engine.directory / ".holdout.seed").read_text()
        self.assertNotIn(seed, json.dumps(p))
        r1 = self.engine.tell({"candidates": [proposal(65), proposal(25)]})
        self.assertEqual(r1["leaders"], {"exact": "c001", "bounded": "c002"})
        r2 = self.tell(proposal(25, "c002"), proposal(60, "c001"))
        self.assertEqual(r2["attempts"][0]["duplicate_of"], "c002")
        self.assertEqual(r2["leaders"], {"exact": "c004", "bounded": "c002"})
        self.assertEqual(self.adapter.dev_calls, [65, 25, 60])
        self.assertEqual(self.engine.status()["remaining_slots"], 0)
        self.assertEqual(self.engine.lock()["id"], "c004")
        with self.assertRaisesRegex(ValueError, "locked"):
            self.engine.ask()
        verdict = self.engine.audit()
        self.assertEqual(verdict["retained"], "c004")
        self.assertEqual(verdict["seed_commitment"], commit_seed(seed))
        self.assertEqual(self.engine.audit(), verdict)
        self.assertEqual(len(self.adapter.audit_calls), 1)

    def test_interrupted_search_recovers_same_reserved_slot(self):
        self.engine.ask()
        self.adapter.crash = 70
        with self.assertRaises(KeyboardInterrupt):
            self.engine.tell({"candidates": [proposal(65), proposal(70)]})
        self.assertEqual(self.engine.status()["phase"], "evaluating")
        self.assertEqual(self.engine.status()["attempted_slots"], 2)
        self.adapter.crash = None
        self.assertEqual(self.engine.resume()["round"], 1)
        self.assertEqual(self.adapter.dev_calls, [65, 70, 70])
        self.assertEqual(self.engine.ask()["context"]["round"], 2)

    def test_invalid_json_and_missing_payload_count(self):
        self.engine.ask()
        result = self.engine.tell(b'{"candidates":[{"graph":1e999}]}')
        self.assertEqual(
            [row["status"] for row in result["attempts"]], ["invalid", "invalid"]
        )
        second = self.tell(proposal(100))
        self.assertEqual(
            [row["status"] for row in second["attempts"]], ["duplicate", "invalid"]
        )
        self.assertEqual(self.engine.lock()["id"], "original")

    def test_provider_transport_fails_with_bounded_retries(self):
        class Provider:
            calls = 0

            def propose(self, request):
                self.calls += 1
                raise OSError("offline")

        provider = Provider()
        for _ in range(4):
            self.assertIn("provider_error", self.engine.run(provider))
        self.assertEqual(provider.calls, 3)
        self.assertEqual(self.engine.status()["attempted_slots"], 0)
        self.engine.tell({"candidates": [proposal(65), proposal(25)]})
        self.assertEqual(self.engine.status()["attempted_slots"], 2)

    def test_audit_exact_failure_falls_back_without_reselection(self):
        self.tell(proposal(65), proposal(25))
        with self.assertRaisesRegex(ValueError, "budget remains"):
            self.engine.lock()
        self.assertEqual(self.engine.lock(early=True)["id"], "c001")
        self.adapter.audit_exact = False
        result = self.engine.audit()
        self.assertEqual(result["retained"], "original")
        self.assertEqual(result["fraction_savings"], 0)
        self.assertIn("differs on holdout", result["reason"])
        self.assertEqual(len(self.adapter.audit_calls), 1)

    def test_audit_interrupted_does_not_rerun(self):
        self.tell(proposal(65), proposal(25))
        self.engine.lock(early=True)
        with self.engine.open() as state:
            state["audit"] = {"status": "running"}
            self.engine.save(state)
        self.assertEqual(self.engine.audit()["status"], "interrupted")
        self.assertEqual(self.adapter.audit_calls, [])

    def test_identity_change_blocks_writes(self):
        self.adapter.version = 2
        self.assertEqual(self.engine.status()["phase"], "ready")
        with self.assertRaisesRegex(ValueError, "frozen identity"):
            self.engine.ask()
