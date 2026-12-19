"""Check bounded development attribution with synthetic graph and reading fixtures."""

from copy import deepcopy
import unittest

from ispopt.explore.engine import fingerprint
from ispopt.workflow.attribution import assess, validate


CONTRACT = {"family": "arithmetic", "expect": [{"node": "point", "change": "body"}]}
BASE = {
    "version": 1,
    "output": "point",
    "nodes": [
        {"id": "point", "body": "return p[0];"},
        {"id": "other", "body": "return p[1];"},
    ],
}


def reading(identifier, cost, graph, *, exact=True, logic=80, memory=20):
    return {
        "id": identifier,
        "parent": "original",
        "round": 1,
        "status": "scored",
        "graph": graph,
        "evaluation": {
            "cost": cost,
            "passes": True,
            "exact": exact,
            "diagnostics": {"resource_components": {"logic": logic, "memory": memory}},
        },
    }


class AttributionTests(unittest.TestCase):
    def setUp(self):
        self.base = reading("original", 100, deepcopy(BASE))
        changed = deepcopy(BASE)
        changed["nodes"][0]["body"] = "return p[0] + 0;"
        self.candidate = reading("c001", 70, changed, logic=50)

    def assess(self, candidate=None, *, siblings=(), records=(), contract=CONTRACT):
        return assess(
            self.candidate if candidate is None else candidate,
            self.base,
            self.base["graph"],
            records,
            contract,
            "met",
            siblings,
        )

    def test_same_parent_and_same_round_sibling_is_an_isolated_control(self):
        sibling = reading("c002", 92, deepcopy(BASE), logic=72)
        compared = self.assess(siblings=[sibling])
        self.assertEqual(compared["verdict"], "consistent")
        self.assertEqual(compared["deltas"]["total"], -30)
        self.assertEqual(
            compared["control"],
            {
                "candidate": "c002",
                "total_delta": -22,
                "passes": True,
                "exact": True,
            },
        )
        self.assertEqual(compared["diagnosis"], "paired_gain")

    def test_unrelated_edit_or_quality_difference_confounds_control(self):
        sibling_graph = deepcopy(BASE)
        sibling_graph["nodes"][1]["body"] = "return p[1] + 1;"
        sibling = reading("c002", 92, sibling_graph)
        compared = self.assess(siblings=[sibling])
        self.assertIsNone(compared["control"])
        self.assertEqual(compared["diagnosis"], "gain_unisolated")
        sibling = reading("c002", 92, deepcopy(BASE), exact=False)
        compared = self.assess(siblings=[sibling])
        self.assertEqual(compared["diagnosis"], "quality_confounded")
        self.assertEqual(compared["next"], "request_quality_matched_control")

    def test_prototype_must_match_measured_candidate_outputs(self):
        prototype = {
            "id": "r1a1",
            "proposal": {
                "action": "program",
                "target": {
                    "kind": "node",
                    "node": "point",
                    "bindings": {"x": "p[0]"},
                    "variables": {"x": [0, 3]},
                },
            },
            "evidence": {
                "status": "supported",
                "outputDigest": fingerprint([0, 1, 2, 3]),
            },
        }
        contract = {**CONTRACT, "prototype": "r1a1"}
        validate(contract, ["r1a1"], [prototype], [self.base["graph"]])
        self.assertEqual(
            self.assess(records=[prototype], contract=contract)["prototype"], "matched"
        )
        candidate = deepcopy(self.candidate)
        candidate["graph"]["nodes"][0]["body"] = "return p[0] + 1;"
        compared = self.assess(candidate, records=[prototype], contract=contract)
        self.assertEqual(compared["prototype"], "different")
        self.assertEqual(compared["verdict"], "mismatch")
        with self.assertRaises(ValueError):
            validate(contract, [], [prototype], [self.base["graph"]])

    def test_cost_transfer_uses_comparable_parent_components(self):
        candidate = reading("c001", 105, self.candidate["graph"], logic=50, memory=55)
        compared = self.assess(candidate)
        self.assertEqual(compared["diagnosis"], "cost_transfer")
        self.assertEqual(compared["next"], "trace_resource_tradeoff")
        self.assertEqual(compared["deltas"]["total"], 5)
        self.assertEqual(compared["deltas"]["logic"], -30)
        self.assertEqual(compared["deltas"]["memory"], 35)
        self.assertIsNone(compared["deltas"]["traffic"])

    def test_missing_graph_is_unknown_and_unimplemented_change_is_mismatch(self):
        unknown = self.assess(reading("c001", 70, None))
        self.assertEqual(unknown["verdict"], "unknown")
        self.assertIsNone(unknown["checks"][0]["observed"])
        mismatch = self.assess(reading("c001", 70, deepcopy(BASE)))
        self.assertEqual(mismatch["verdict"], "mismatch")
        self.assertFalse(mismatch["checks"][0]["observed"])
        self.assertEqual(mismatch["next"], "check_implementation")


if __name__ == "__main__":
    unittest.main()
