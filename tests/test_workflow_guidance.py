"""Verify autonomous decisions with controlled and read-only development evidence."""

from copy import deepcopy
import json
from pathlib import Path
import unittest

from ispopt.explore.engine import Engine
from ispopt.workflow.guidance import enrich_request


GRAPH = {
    "output": "mix",
    "nodes": [
        {
            "id": "smooth",
            "kind": "map",
            "inputs": [{"source": "current"}],
            "level": 1,
            "bits": 12,
            "storage": "line",
            "body": "fixture",
        },
        {
            "id": "mix",
            "kind": "map",
            "inputs": [{"source": "smooth"}, "reference"],
            "level": 0,
            "bits": 10,
            "storage": "inline",
            "body": "fixture",
        },
        {"id": "unused", "inputs": ["current"], "storage": "frame"},
    ],
}


def measured(identifier, cost, category, parent="original", *, gate=None):
    result = {
        "id": identifier,
        "parent": parent,
        "category": category,
        "graph_delta": {"changed_nodes": {"smooth": ["bits"]}},
        "evaluation": {
            "cost": cost,
            "passes": category in ("exact", "bounded"),
            "exact": category == "exact",
            "diagnostics": {
                "resource_components": {"logic": 20, "memory": cost - 20},
            },
        },
    }
    if gate is not None:
        diagnostics = result["evaluation"]["diagnostics"]
        diagnostics["quality_failures"] = [
            {"measure": "ghost", "scope": "motion", "limit": 10, "observed": gate}
        ]
        diagnostics["counterexamples"] = [
            {"scene": "motion", "error": gate, "hidden_fixture_field": "excluded"}
        ]
    return result


def request(*history, slots=2, remaining=4, selection="cheapest"):
    base = measured("original", 100, "exact")
    return {
        "slots": slots,
        "response_schema": {"type": "object"},
        "context": {
            "slots": slots,
            "remaining": {"rounds": remaining // slots, "slots": remaining},
            "objective": {"selection": selection},
            "baseline": {**base, "graph": GRAPH},
            "history": list(history),
            "parents": [
                {**row, "graph": GRAPH}
                for row in history
                if row["category"] != "invalid"
            ],
        },
        "plan": {
            "slots": [{"parent": "original"}],
            "instructions": "Frozen instructions.",
        },
    }


def design_trial(row, number, family, *, observed, expected, falsified):
    return {
        **row,
        "round": number,
        "designEvidence": {
            "version": 1,
            "scope": "development_actual_parent",
            "structure_family": family,
            "expected_delta": {"total": expected},
            "observed_delta": {"total": observed},
            "falsifier_result": {
                "status": "falsified" if falsified else "not_falsified"
            },
            "private_text": "PRIVATE_RAW_HYPOTHESIS",
        },
    }


class GuidanceTests(unittest.TestCase):
    def plan(self, request_data):
        before = deepcopy(request_data)
        result = enrich_request(request_data)
        self.assertEqual(request_data, before)
        self.assertEqual(result["context"], before["context"])
        self.assertEqual(result["slots"], before["slots"])
        self.assertEqual(result["response_schema"], before["response_schema"])
        self.assertEqual(result["plan"]["slots"], before["plan"]["slots"])
        self.assertIn("Frozen instructions.", result["plan"]["model_instructions"])
        self.assertIn("plan.autonomy.slots", result["plan"]["model_instructions"])
        guidance = result["plan"]["autonomy"]
        self.assertEqual(len(guidance["slots"]), before["slots"])
        self.assertEqual(guidance["remaining"], before["context"]["remaining"])
        parents = {"original", *(row["id"] for row in before["context"]["parents"])}
        self.assertTrue(all(row["parent_id"] in parents for row in guidance["slots"]))
        return guidance

    def test_anchor_traces_only_original_active_dependencies(self):
        guidance = self.plan(request())
        self.assertEqual(
            [row["mode"] for row in guidance["slots"]], ["anchor", "innovate"]
        )
        path = guidance["slots"][0]["experiment"]["path"]
        self.assertEqual(path["output"], "mix")
        self.assertEqual(
            [node["id"] for node in path["focus_nodes"]], ["smooth", "mix"]
        )
        smooth, mix = path["focus_nodes"]
        self.assertEqual(smooth["sources"], ["current"])
        self.assertEqual(smooth["consumers"], ["mix"])
        self.assertEqual(mix["sources"], ["smooth", "reference"])

    def test_one_prior_design_and_repeated_siblings_do_not_rotate(self):
        first = design_trial(
            measured("c001", 106, "exact"),
            1,
            "cache",
            observed=6,
            expected=-14,
            falsified=True,
        )
        future = design_trial(
            measured("c002", 70, "exact"),
            2,
            "cache",
            observed=-30,
            expected=-20,
            falsified=False,
        )
        data = request(first, future)
        data["context"]["round"] = 2
        result = self.plan(data)
        self.assertEqual(result["evidence"]["lock_candidate"], "original")
        self.assertEqual(
            result["family_coverage"]["families"]["cache"],
            {
                "attempted": 1,
                "measured": 1,
                "passed": 1,
                "contributions": 0,
                "falsified": 1,
                "direction_errors": 1,
            },
        )
        self.assertTrue(
            all("direction" not in slot["experiment"] for slot in result["slots"])
        )
        sibling = design_trial(
            measured("c002", 108, "exact"),
            1,
            "cache",
            observed=8,
            expected=-11,
            falsified=True,
        )
        data = request(first, sibling)
        data["context"]["round"] = 2
        result = self.plan(data)
        self.assertEqual(result["family_coverage"]["recent_stalled_families"], [])
        self.assertEqual(result["family_coverage"]["recent_stalled_edit_patterns"], 0)

    def test_repeated_stalled_family_allocates_distinct_measurable_exploration_without_moving_anchor(
        self,
    ):
        first = design_trial(
            measured("c001", 78, "quality_failed", gate=17),
            1,
            "cache",
            observed=-22,
            expected=-40,
            falsified=True,
        )
        second = design_trial(
            measured("c002", 108, "quality_failed", gate=18),
            2,
            "cache",
            observed=8,
            expected=-12,
            falsified=True,
        )
        data = request(first, second, slots=3, remaining=6, selection="exact-preferred")
        data["context"]["round"] = 3
        data["plan"]["evidence"] = {
            "baseline_measurements": {
                "id": "original",
                "resource_hotspots": {
                    "caches": [{"node": "mix", "replicated_bits": 50}],
                    "stages": [{"node": "smooth", "weighted_logic_per_lane": 20}],
                },
            }
        }
        result = self.plan(data)
        self.assertEqual(
            result["family_coverage"]["recent_stalled_families"], ["cache"]
        )
        self.assertEqual(result["family_coverage"]["families"]["cache"]["falsified"], 2)
        self.assertEqual(
            result["family_coverage"]["families"]["cache"]["direction_errors"], 1
        )
        pivot, innovate, anchor = result["slots"]
        self.assertEqual(
            [slot["mode"] for slot in result["slots"]], ["pivot", "innovate", "anchor"]
        )
        self.assertEqual(anchor["parent_id"], "original")
        self.assertNotIn("direction", anchor["experiment"])
        directions = [slot["experiment"]["direction"] for slot in (pivot, innovate)]
        self.assertEqual(directions[0]["focus_basis"], "measured_resource_hotspot")
        self.assertEqual(len({direction["family_hint"] for direction in directions}), 2)
        self.assertNotIn(
            "cache", {direction["family_hint"] for direction in directions}
        )
        self.assertEqual(len({direction["focus_node"] for direction in directions}), 2)
        for direction in directions:
            self.assertIn(direction["focus_node"], {"smooth", "mix"})
            self.assertEqual(
                direction["falsifier"],
                {
                    "metric": direction["focus_component"] + "_delta",
                    "op": "ge",
                    "threshold": 0,
                },
            )
        self.assertNotIn("PRIVATE_RAW_HYPOTHESIS", json.dumps(result))

    def test_rotation_keeps_a_narrow_quality_repair_on_its_failed_parent(self):
        first = design_trial(
            measured("c001", 81, "quality_failed", gate=17),
            1,
            "cache",
            observed=-19,
            expected=-30,
            falsified=True,
        )
        narrow = design_trial(
            measured("c002", 76, "quality_failed", gate=11),
            2,
            "cache",
            observed=-24,
            expected=-30,
            falsified=True,
        )
        data = request(first, narrow, slots=3, remaining=6, selection="exact-preferred")
        data["context"]["round"] = 3
        result = self.plan(data)
        repair = result["slots"][0]
        self.assertEqual(
            (repair["mode"], repair["parent_id"]), ("repair_quality", "c002")
        )
        self.assertNotIn("direction", repair["experiment"])
        self.assertTrue(
            all(
                "direction" in slot["experiment"]
                for slot in result["slots"][1:]
                if slot["mode"] in ("innovate", "pivot")
            )
        )

    def test_equivalent_edits_trigger_diversity_across_different_labels_and_success_resets_rotation(
        self,
    ):
        first = design_trial(
            measured("c001", 106, "exact"),
            1,
            "cache",
            observed=6,
            expected=-10,
            falsified=True,
        )
        second = design_trial(
            measured("c002", 104, "exact"),
            2,
            "precision",
            observed=4,
            expected=-12,
            falsified=True,
        )
        data = request(first, second, slots=3, remaining=6, selection="exact-preferred")
        data["context"]["round"] = 3
        rotated = self.plan(data)
        archive = rotated["family_coverage"]
        self.assertEqual(archive["recent_stalled_families"], [])
        self.assertEqual(archive["recent_stalled_edit_patterns"], 1)
        self.assertTrue(
            any("direction" in slot["experiment"] for slot in rotated["slots"])
        )
        third = design_trial(
            measured("c003", 75, "exact"),
            3,
            "cache",
            observed=-25,
            expected=-12,
            falsified=False,
        )
        data = request(
            first, second, third, slots=3, remaining=6, selection="exact-preferred"
        )
        data["context"]["round"] = 4
        recovered = self.plan(data)
        self.assertEqual(recovered["evidence"]["lock_candidate"], "c003")
        self.assertEqual(
            recovered["family_coverage"]["families"]["cache"]["contributions"], 1
        )
        self.assertEqual(
            recovered["family_coverage"]["recent_stalled_edit_patterns"], 0
        )
        self.assertTrue(
            all("direction" not in slot["experiment"] for slot in recovered["slots"])
        )

    def test_narrow_miss_repairs_and_wide_repeated_failure_pivots(self):
        anchor = measured("c001", 90, "exact")
        near = measured("c002", 70, "quality_failed", "c001", gate=11)
        narrow = self.plan(request(anchor, near))
        self.assertEqual(
            (narrow["mode"], narrow["parent_id"]), ("repair_quality", "c002")
        )
        experiment = narrow["slots"][0]["experiment"]
        self.assertEqual(
            experiment["relative_to_parent"], {"logic": 0, "memory": -20, "total": -20}
        )
        self.assertEqual(experiment["relative_to_original"]["total"], -30)
        self.assertEqual(
            experiment["counterexamples"], [{"scene": "motion", "error": 11}]
        )
        self.assertEqual(experiment["tightest_development_gates"][0]["scope"], "motion")
        wide = measured("c002", 70, "quality_failed", "c001", gate=16)
        repeated = measured("c003", 65, "quality_failed", "c002", gate=20)
        pivot = self.plan(request(anchor, wide, repeated))
        self.assertEqual((pivot["mode"], pivot["parent_id"]), ("pivot", "c001"))
        self.assertEqual(pivot["reason_codes"], ["repeated_development_gate"])
        self.assertEqual(
            pivot["slots"][0]["experiment"]["avoid_attempts"], ["c002", "c003"]
        )

    def test_validated_frontier_converges_and_correction_keeps_selection(self):
        anchor = measured("c001", 90, "exact")
        bounded = measured("c002", 70, "bounded", "c001")
        self.assertEqual(self.plan(request(anchor, bounded))["mode"], "innovate")
        last = self.plan(
            request(anchor, bounded, remaining=2, selection="exact-preferred")
        )
        self.assertEqual((last["mode"], last["parent_id"]), ("converge", "c001"))
        last = self.plan(request(anchor, bounded, remaining=2))
        self.assertEqual((last["mode"], last["parent_id"]), ("converge", "c002"))
        self.assertEqual(
            [row["mode"] for row in last["slots"]], ["converge", "innovate"]
        )

    def test_bounded_fallback_is_lockable_under_exact_preference(self):
        exact = measured("c001", 100, "exact")
        bounded = measured("c002", 70, "bounded")
        lookup = self.plan(request(exact, bounded, selection="exact-preferred"))
        self.assertEqual(lookup["mode"], "anchor")
        self.assertEqual(lookup["evidence"]["exact_anchor"], "original")
        self.assertEqual(lookup["evidence"]["lock_candidate"], "c002")
        late = self.plan(
            request(exact, bounded, remaining=2, selection="exact-preferred")
        )
        self.assertEqual((late["mode"], late["parent_id"]), ("converge", "c002"))

    def test_signed_min_and_max_gates_retain_correct_slack(self):
        row = measured("c001", 65, "quality_failed")
        row["evaluation"]["diagnostics"]["quality_failures"] = [
            {"measure": "minimum_motion_response", "limit": -10, "observed": -11},
            {"measure": "bias_max", "limit": -10, "observed": -9},
        ]
        result = self.plan(request(row))
        self.assertEqual(
            [slot["mode"] for slot in result["slots"]], ["repair_quality", "innovate"]
        )
        gates = result["slots"][0]["experiment"]["tightest_development_gates"]
        self.assertEqual(
            [
                (gate["measure"], gate["direction"], gate["normalized_slack"])
                for gate in gates
            ],
            [("bias_max", "max", -0.1), ("minimum_motion_response", "min", -0.1)],
        )

    def test_structural_repair_uses_only_supplied_parent_and_localized_error(self):
        invalid = {"id": "c001", "category": "invalid"}
        rejected = {
            "id": "c002",
            "parent": "original",
            "category": "error",
            "failure_guidance": {
                "code": "line_consumer_count",
                "locations": [{"node": "smooth", "field": "storage", "value": "line"}],
                "advice": "volatile private text",
            },
        }
        available = self.plan(request(invalid, rejected))
        self.assertEqual(
            (available["mode"], available["parent_id"]), ("repair_structure", "c002")
        )
        self.assertEqual(
            available["slots"][0]["experiment"]["structure_failure"],
            {
                "code": "line_consumer_count",
                "locations": [{"node": "smooth", "field": "storage"}],
            },
        )
        self.assertNotIn("volatile private text", str(available))
        no_parent = request(invalid, rejected)
        no_parent["context"]["parents"] = []
        self.assertEqual(self.plan(no_parent)["mode"], "pivot")

    def test_unmeasured_and_audit_only_fields_never_supply_evidence(self):
        invalid = {
            "id": "c001",
            "category": "invalid",
            "audit": {"cost": 1},
            "holdout_seed": "x",
            "reason": "private fixture marker",
        }
        data = request(invalid)
        decision = self.plan(data)
        self.assertNotEqual(decision["mode"], "repair_quality")
        self.assertIsNone(decision["slots"][0]["experiment"]["structure_failure"])
        self.assertNotIn("private fixture marker", str(decision))
        self.assertNotIn("holdout_seed", str(decision))
        self.assertEqual(decision["evidence"]["lowest_cost_pass"], "original")

    def test_existing_a_stage_development_trajectories_read_only(self):
        ledgers = (
            Path(__file__).resolve().parents[1]
            / "benchmark/results/explore_ab/A/ledgers"
        )
        if not all((ledgers / f"system{i}.json").is_file() for i in (1, 2)):
            self.skipTest("private development archives are local workspace artifacts")
        actual = {}
        for group in ("system1", "system2"):
            state = json.loads((ledgers / f"{group}.json").read_text())
            development = {
                key: state[key] for key in ("task", "objective", "baseline", "limits")
            }
            development["rounds"] = state["rounds"][:2]
            development["attempts"] = [
                row for row in state["attempts"] if row["round"] < 3
            ]
            raw = Engine(ledgers, None)._request(development)
            self.assertNotIn("holdout_seed", raw["context"])
            actual[group] = enrich_request(raw)["plan"]["autonomy"]
        self.assertEqual(actual["system1"]["mode"], "pivot")
        self.assertGreater(
            actual["system1"]["evidence"]["recent_rejected_or_duplicate"], 0
        )
        self.assertEqual(actual["system2"]["mode"], "converge")
        self.assertEqual(
            actual["system2"]["evidence"]["recent_rejected_or_duplicate"], 0
        )
        self.assertEqual(actual["system1"]["remaining"], actual["system2"]["remaining"])


if __name__ == "__main__":
    unittest.main()
