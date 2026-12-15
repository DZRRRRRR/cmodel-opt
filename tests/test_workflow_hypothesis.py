"""Exercise optional design metadata and independently checked development evidence."""

from copy import deepcopy
import json
import unittest

from ispopt.workflow.hypothesis import (
    design_evidence,
    design_schema,
    validate_design,
    validate_design_evidence,
)
from ispopt.workflow.review import reading


def graph(intermediate):
    return {
        "output": "PRIVATE_OUT",
        "nodes": [
            {"id": "PRIVATE_INPUT", "inputs": ["image"]},
            {"id": intermediate, "inputs": [{"source": "PRIVATE_INPUT"}]},
            {"id": "PRIVATE_OUT", "inputs": [{"source": intermediate}]},
        ],
    }


PARENT_GRAPH = graph("PRIVATE_STORAGE")
CANDIDATE_GRAPH = graph("PRIVATE_STREAM")


def design():
    return {
        "version": 1,
        "structure_family": "other",
        "affected_paths": [
            ["image", "PRIVATE_INPUT", "PRIVATE_STORAGE", "PRIVATE_OUT"],
            ["PRIVATE_STREAM"],
        ],
        "expected_delta": {"logic": 4, "memory": -32, "traffic": None, "total": -28},
        "preserved_invariants": ["interface", "phase", "other"],
        "falsifier": {"metric": "total_delta", "op": "ge", "threshold": -10},
    }


def row(identifier, cost, logic, memory, *, false_exact=False):
    return {
        "id": identifier,
        "category": "bounded",
        "parent": "original",
        "proposal": {"hypothesis": "PRIVATE_MODEL_FREE_TEXT", "design": design()},
        "graph": CANDIDATE_GRAPH if identifier != "original" else PARENT_GRAPH,
        "evaluation": {
            "passes": True,
            "exact": false_exact,
            "cost": cost,
            "error": {"mae": 1, "p99": 2, "max": 4},
            "diagnostics": {
                "resource_components": {
                    "logic": logic,
                    "memory": memory,
                    "PRIVATE_COMPONENT": 8,
                },
                "private_witness": "PRIVATE_DIAGNOSTIC",
            },
        },
    }


def public(private):
    return {
        "id": private["id"],
        "category": private["category"],
        "evaluation": reading(private.get("evaluation", {})),
    }


class DesignHypothesisTests(unittest.TestCase):
    def test_schema_is_independent_and_proposal_stays_optional(self):
        schema = design_schema()
        self.assertEqual(schema["type"], "object")
        self.assertFalse(schema["additionalProperties"])
        self.assertEqual(set(schema["required"]), set(design()))
        schema["properties"]["structure_family"]["enum"].clear()
        self.assertIn(
            "other", design_schema()["properties"]["structure_family"]["enum"]
        )
        candidate = row("c001", 95, 24, 71)
        candidate["proposal"].pop("design")
        parent = row("original", 100, 20, 80)
        self.assertIsNone(design_evidence(candidate, parent))
        validate_design_evidence(None, public(candidate), public(parent))

    def test_accepts_parent_and_candidate_paths_and_single_node_local_design(self):
        validate_design(design(), PARENT_GRAPH, CANDIDATE_GRAPH)
        local = {**design(), "affected_paths": [["PRIVATE_STREAM"]]}
        validate_design(local, PARENT_GRAPH, CANDIDATE_GRAPH)
        opaque = {**design(), "affected_paths": []}
        validate_design(opaque, {"native": "a"}, {"native": "b"})
        with self.assertRaisesRegex(ValueError, "requires one path"):
            validate_design(opaque, PARENT_GRAPH, CANDIDATE_GRAPH)

    def test_disconnected_mixed_or_unknown_paths_are_rejected(self):
        for path in [
            ["PRIVATE_STORAGE", "PRIVATE_STREAM", "PRIVATE_OUT"],
            ["PRIVATE_OUT", "PRIVATE_STREAM"],
            ["UNKNOWN"],
            ["image"],
            ["PRIVATE_OUT", "PRIVATE_OUT"],
        ]:
            with self.subTest(path=path), self.assertRaises(ValueError):
                validate_design(
                    {**design(), "affected_paths": [path]},
                    PARENT_GRAPH,
                    CANDIDATE_GRAPH,
                )

    def test_malformed_prediction_and_falsifier_fail_closed(self):
        for edit in [
            {"version": True},
            {"structure_family": "PRIVATE_FREE_TEXT"},
            {"preserved_invariants": ["other", "other"]},
            {"private": "PRIVATE_MODEL_FREE_TEXT"},
            {
                "expected_delta": {
                    "logic": True,
                    "memory": -32,
                    "traffic": None,
                    "total": -28,
                }
            },
            {
                "expected_delta": {
                    "logic": 4,
                    "memory": -32,
                    "traffic": None,
                    "total": float("nan"),
                }
            },
            {"falsifier": {"metric": "holdout_mae", "op": "ge", "threshold": 0}},
            {"falsifier": {"metric": "mae", "op": "ge", "threshold": -1}},
            {"falsifier": {"metric": "passes", "op": "ge", "threshold": 1}},
        ]:
            with self.subTest(edit=edit), self.assertRaises(ValueError):
                validate_design({**design(), **edit}, PARENT_GRAPH, CANDIDATE_GRAPH)

    def test_uses_actual_parent_reading_and_publishes_no_private_labels(self):
        candidate = row("c002", 95, 24, 71)
        parent = row("c001", 100, 20, 80)
        parent["graph"] = PARENT_GRAPH
        candidate["parent"] = "c001"
        evidence = design_evidence(candidate, parent)
        self.assertEqual(
            evidence["observed_delta"],
            {
                "logic": 4,
                "memory": -9,
                "traffic": None,
                "total": -5,
            },
        )
        self.assertEqual(
            evidence["falsifier_result"], {"status": "falsified", "observed": -5}
        )
        self.assertEqual(evidence["expected_delta"]["total"], -28)
        self.assertTrue(all(len(item) == 64 for item in evidence["path_hashes"]))
        self.assertNotIn("PRIVATE_", json.dumps(evidence))
        validate_design_evidence(evidence, public(candidate), public(parent))
        candidate["proposal"]["design"]["expected_delta"]["total"] = 6
        self.assertEqual(evidence["expected_delta"]["total"], -28)
        unrelated = row("original", 120, 20, 80)
        with self.assertRaisesRegex(ValueError, "conflicts"):
            validate_design_evidence(evidence, public(candidate), public(unrelated))

    def test_falsifier_never_invents_a_result_for_missing_measurements(self):
        candidate = row("c001", 75, 24, 51)
        parent = row("original", 100, 20, 80)
        for metric, expect in (
            ("total_delta", {"status": "not_falsified", "observed": -25}),
            ("traffic_delta", {"status": "unmeasured", "observed": None}),
            ("max", {"status": "falsified", "observed": 4}),
        ):
            candidate["proposal"]["design"]["falsifier"] = {
                "metric": metric,
                "op": "ge",
                "threshold": 4 if metric == "max" else -10,
            }
            evidence = design_evidence(candidate, parent)
            self.assertEqual(evidence["falsifier_result"], expect)
            validate_design_evidence(evidence, public(candidate), public(parent))
        candidate["proposal"]["design"]["falsifier"] = {
            "metric": "exact",
            "op": "eq",
            "threshold": 0,
        }
        candidate.pop("evaluation")
        evidence = design_evidence(candidate, parent)
        self.assertEqual(
            evidence["falsifier_result"], {"status": "unmeasured", "observed": None}
        )
        self.assertTrue(
            all(value is None for value in evidence["observed_delta"].values())
        )
        validate_design_evidence(evidence, public(candidate), public(parent))

    def test_public_readings_reject_mismatched_values_labels_and_falsifier_outcomes(
        self,
    ):
        candidate = row("c001", 95, 24, 71)
        parent = row("original", 100, 20, 80)
        evidence = design_evidence(candidate, parent)
        for key, value in [
            ("scope", "holdout"),
            ("design_hash", "PRIVATE_FREE_TEXT"),
            ("path_hashes", ["PRIVATE_GRAPH_PATH"]),
            ("observed_delta", {**evidence["observed_delta"], "logic": 3}),
            ("falsifier_result", {"status": "not_falsified", "observed": -5}),
            ("falsifier_result", {"status": "falsified", "observed": object()}),
        ]:
            changed = deepcopy(evidence)
            changed[key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                validate_design_evidence(changed, public(candidate), public(parent))


if __name__ == "__main__":
    unittest.main()
