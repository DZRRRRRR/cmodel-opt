import json
import unittest

from ispopt.explore.engine import graph_delta
from ispopt.workflow.contrasts import contrast_evidence


def graph(bits=12, body="PRIVATE_SOURCE_BODY", output_width=10):
    return {
        "version": 1,
        "nodes": [
            {"id": "filter", "bits": bits, "body": body},
            {"id": "out", "bits": output_width},
        ],
        "output": "out",
    }


def row(ident, parent=None, when=0, *, actual=None, delta=None, **evaluation):
    result = {
        "id": ident,
        "round": when,
        "evaluation": {"cost": 100, **evaluation},
    }
    if parent:
        result["parent"] = parent
    if actual is not None:
        result["graph"] = actual
    if delta is not None:
        result["graph_delta"] = delta
    return result


def request(*rows, parents=(), original=None, objective=None):
    return {
        "round": 5,
        "baseline": original or row("original", actual=graph()),
        "history": list(rows),
        "parents": list(parents),
        "objective": objective
        or {
            "external_probe_limits": {"output_max_delta": 12},
            "development": {"scenes": ["read_noise", "motion"]},
        },
    }


def probe_fail(probe, observed):
    return {
        "measure": f"probe.{probe}.output_max_delta",
        "observed": observed,
        "limit": 12,
    }


def peak(probe, abs_error, pos):
    return {"probe": probe, "abs_error": abs_error, "position_yx": pos}


def gate(measure, scope, observed, limit, *, direction="max"):
    return {
        "measure": measure,
        "scope": scope,
        "observed": observed,
        "limit": limit,
        "direction": direction,
        "margin": limit - observed if direction == "max" else observed - limit,
    }


class TestContrastEvidence(unittest.TestCase):
    def test_uses_actual_parent_and_does_not_equate_probe_and_peak(self):
        old_graph, new_graph = graph(11), graph(10)
        a = row(
            "c004",
            "original",
            2,
            actual=old_graph,
            cost=80,
            error={"max": 27, "mae": 0.5},
            diagnostics={
                "resource_components": {"logic": 50, "memory": 30},
                "quality_failures": [
                    probe_fail("motion_high", 27),
                    probe_fail("border_and_impulse", 17),
                    probe_fail("flash", 19),
                ],
                "fixed_probes": {
                    "max_error_positions": [
                        peak("motion_high", 27, [0, 0]),
                        peak("border_and_impulse", 17, [1, 0]),
                        peak("flash", 19, [0, 1]),
                    ]
                },
            },
        )
        b = row(
            "c006",
            "c004",
            3,
            delta=graph_delta(old_graph, new_graph),
            cost=78,
            passes=False,
            error={"max": 15, "mae": 0.5},
            diagnostics={
                "resource_components": {"logic": 46, "memory": 32},
                "quality_failures": [probe_fail("border_and_impulse", 15)],
                "fixed_probes": {
                    "max_error_positions": [
                        peak("motion_high", 8, [0, 0]),
                        peak("border_and_impulse", 15, [1, 1]),
                    ]
                },
            },
        )
        result = contrast_evidence(request(a, b, parents=[a]))
        comparison = result["parent_transitions"][0]
        self.assertEqual(
            ("c004", "c006"), (comparison["parent_id"], comparison["child_id"])
        )
        self.assertEqual("single_node", comparison["attribution"])
        self.assertEqual("recorded_parent_delta", comparison["graph_change"]["basis"])
        self.assertEqual(-2, comparison["resource_changes"]["total"]["delta"])
        self.assertEqual(-4, comparison["resource_changes"]["logic"]["delta"])
        self.assertEqual(2, comparison["resource_changes"]["memory"]["delta"])
        self.assertEqual(-12, comparison["quality_changes"]["max"]["delta"])
        observations = {gate["probe"]: gate for gate in comparison["gate_comparisons"]}
        self.assertEqual("recovered", observations["motion_high"]["status"])
        self.assertEqual(
            "same_position", observations["motion_high"]["peak_positions"]["status"]
        )
        self.assertEqual("still_failed", observations["border_and_impulse"]["status"])
        self.assertEqual(
            "moved", observations["border_and_impulse"]["peak_positions"]["status"]
        )
        self.assertEqual("not_retested", observations["flash"]["status"])
        self.assertIsNone(observations["flash"]["after"])
        self.assertTrue(
            any(
                priority["gate"]["probe"] == "motion_high"
                and priority["gate"]["limit"] == 12
                and priority["failure_id"] == "c004"
                for priority in result["retest_priorities"]
            )
        )

    def test_truncated_gates_require_exact_identity_even_for_passing_child(self):
        failure = gate("scene_vs_original_mae", "motion", 3, 2)
        parent = row("c001", "original", 1, diagnostics={"quality_failures": [failure]})
        alternative_readings = [
            gate("scene_vs_original_mae", "read_noise", 0, 2),
            gate("scene_vs_original_mae", "motion", 0, 3),
            gate("scene_vs_original_mae", "motion", 3, 2, direction="min"),
        ]
        child = row(
            "c002",
            "c001",
            2,
            passes=True,
            diagnostics={
                "quality_margins": alternative_readings,
            },
        )
        transitions = contrast_evidence(request(parent, child))["parent_transitions"]
        self.assertEqual(
            "not_retested", transitions[0]["gate_comparisons"][0]["status"]
        )
        self.assertIsNone(transitions[0]["gate_comparisons"][0]["after"])

    def test_siblings_compare_actual_graphs_and_keep_source_private(self):
        base = graph()
        a = graph(10, "PRIVATE_REWRITE_A")
        b = graph(11, "PRIVATE_REWRITE_A")
        c = graph(11, "PRIVATE_REWRITE_B", 9)
        rows = [
            row("c001", "original", 1, actual=a, delta=graph_delta(base, a), cost=90),
            row("c002", "original", 1, actual=b, delta=graph_delta(base, b), cost=95),
            row("c003", "original", 1, actual=c, delta=graph_delta(base, c), cost=91),
        ]
        result = contrast_evidence(request(*rows, parents=rows))
        contrast = result["sibling_contrast"]
        self.assertEqual(("c001", "c002"), (contrast["left_id"], contrast["right_id"]))
        self.assertEqual(
            {"node": "filter", "field": "bits", "before": 10, "after": 11},
            contrast["controls"]["isolated_field"],
        )
        self.assertEqual(1, contrast["controls"]["unchanged_node_count"])
        self.assertEqual(5, contrast["resource_changes"]["total"]["delta"])
        self.assertNotIn("PRIVATE_", json.dumps(result))
        graphless = [
            {key: value for key, value in item.items() if key != "graph"}
            for item in rows
        ]
        self.assertIsNone(contrast_evidence(request(*graphless))["sibling_contrast"])

    def test_complete_graph_changes_include_order_and_unknown_fields(self):
        a, b = graph(), graph(11)
        b["nodes"].reverse()
        b["nodes"][1]["extra"] = "PRIVATE_FLAG"
        original = row("original", actual=a)
        child = row("c001", "original", 1, actual=b)
        comparison = contrast_evidence(request(child, original=original))[
            "parent_transitions"
        ][0]
        self.assertEqual("compound", comparison["attribution"])
        self.assertTrue(comparison["graph_change"]["other_changes"])
        self.assertTrue(comparison["graph_change"]["node_order_changed"])
        self.assertNotIn("PRIVATE_FLAG", json.dumps(comparison))
        incomplete = row(
            "c001", "original", 1, delta={"changed_nodes": {"filter": ["bits"]}}
        )
        comparison = contrast_evidence(request(incomplete))["parent_transitions"][0]
        self.assertEqual("unattributable", comparison["attribution"])

    def test_missing_parent_and_private_inputs_do_not_imply_zero_or_a_new_failure(self):
        row_without_parent = row(
            "c002",
            "c001",
            2,
            cost=91,
            diagnostics={
                "resource_components": {"memory": 31, "private_metric": -100},
                "quality_failures": [
                    probe_fail("motion_high", 17),
                    probe_fail("private_probe", 50),
                ],
                "holdout": {"details": "PRIVATE_HOLDOUT"},
            },
        )
        current_round = row("c003", "original", 5, actual=graph(9))
        result = contrast_evidence(request(row_without_parent, current_round))
        self.assertEqual(1, len(result["parent_transitions"]))
        comparison = result["parent_transitions"][0]
        self.assertIsNone(comparison["resource_changes"]["memory"]["delta"])
        self.assertEqual(
            "parent_not_measured", comparison["gate_comparisons"][0]["status"]
        )
        self.assertNotIn("private", json.dumps(result).lower())
        json.dumps(result, allow_nan=False)

    def test_richer_history_preserves_probe_readings_without_a_peak_witness(self):
        parent = row(
            "c001",
            "original",
            1,
            actual=graph(13),
            diagnostics={
                "quality_failures": [probe_fail("motion_high", 27)],
                "fixed_probes": {
                    "max_error_positions": [peak("motion_high", 27, [0, 0])]
                },
            },
        )
        richer = row(
            "c002",
            "c001",
            2,
            diagnostics={
                "fixed_probes": {
                    "image_probe_summary": {"motion_high": {"max": 8}},
                    "max_error_positions": None,
                },
            },
        )
        brief = row(
            "c002", "c001", 2, actual=graph(12), diagnostics={"fixed_probes": None}
        )
        result = contrast_evidence(request(parent, richer, parents=[parent, brief]))
        transition = result["parent_transitions"][0]
        self.assertEqual("full_graphs", transition["graph_change"]["basis"])
        evidence = transition["gate_comparisons"][0]
        self.assertEqual("recovered", evidence["status"])
        self.assertEqual(-19, evidence["delta"])
        self.assertEqual(
            {"before": [0, 0], "after": None, "status": "unknown"},
            evidence["peak_positions"],
        )

    def test_bounded_even_with_many_compound_contrasts(self):
        def expanded(bits, suffix):
            nodes = [
                {"id": f"node_{index}_{suffix}", "bits": bits} for index in range(32)
            ]
            return {"version": 1, "nodes": nodes, "output": nodes[-1]["id"]}

        original_graph = expanded(12, "x" * 48)
        variant_a = expanded(11, "x" * 48)
        variant_b = expanded(10, "y" * 48)
        original = row(
            "original", actual=original_graph, diagnostics={"fixed_probes": None}
        )
        seed = row(
            "c001",
            "original",
            1,
            actual=variant_a,
            diagnostics={
                "quality_failures": [probe_fail("motion_high", 27)],
                "fixed_probes": {"max_error_positions": None},
            },
        )
        repaired = row(
            "c002",
            "c001",
            2,
            actual=variant_b,
            diagnostics={
                "fixed_probes": {"image_probe_summary": {"motion_high": {"max": 8}}},
            },
        )
        siblings = [
            row(f"c{index:03d}", "original", 4, actual=variant_b, cost=100 - index)
            for index in range(3, 16)
        ]
        result = contrast_evidence(
            request(seed, repaired, *siblings, original=original)
        )
        self.assertLessEqual(len(json.dumps(result, separators=(",", ":"))), 5000)
        self.assertEqual(
            "parent:c001:c002", result["parent_transitions"][0]["evidence_id"]
        )
        self.assertEqual(
            "recovered",
            result["parent_transitions"][0]["gate_comparisons"][0]["status"],
        )
        self.assertIsNotNone(result["sibling_contrast"])

    def test_schedule_resources_ignore_nested_or_legacy_component_aliases(self):
        direct = {
            "lanes": 2,
            "cycles_per_frame_proxy": 400,
            "peak_replicated_cache_bits": 50,
        }
        forged = dict.fromkeys(direct, 999)
        parent = row(
            "original",
            actual=graph(),
            diagnostics={
                "resource": {**direct, "components": {**forged, "logic": 3}},
                "resource_components": forged,
            },
        )
        candidate = row(
            "c001",
            "original",
            1,
            diagnostics={
                "resource": {
                    "lanes": 4,
                    "cycles_per_frame_proxy": 200,
                    "components": forged,
                },
                "resource_components": {**forged, "logic": 5},
            },
        )
        evidence = contrast_evidence(request(candidate, original=parent))[
            "parent_transitions"
        ][0]
        reading = evidence["resource_changes"]
        self.assertEqual({"before": 2, "after": 4, "delta": 2}, reading["lanes"])
        self.assertEqual(-200, reading["cycles_per_frame_proxy"]["delta"])
        self.assertEqual(
            {"before": 50, "after": None, "delta": None},
            reading["peak_replicated_cache_bits"],
        )
        self.assertEqual(2, reading["logic"]["delta"])

    def test_conflicting_probe_sources_and_bad_contract_are_unmeasured(self):
        parent = row(
            "c001",
            "original",
            1,
            diagnostics={
                "quality_failures": [probe_fail("motion_high", 27)],
            },
        )
        opposite_scope = {
            **probe_fail("motion_high", 8),
            "scope": "motion",
            "margin": 4,
        }
        wrong_limit = {**probe_fail("motion_high", 8), "limit": 20, "margin": 12}
        opposite_direction = {
            **probe_fail("motion_high", 8),
            "direction": "min",
            "margin": -4,
        }
        for diagnostics in (
            {
                "fixed_probes": {
                    "image_probe_summary": {"motion_high": {"max": 8}},
                    "max_error_positions": [peak("motion_high", 25, [0, 0])],
                }
            },
            {
                "fixed_probes": {
                    "image_probe_summary": {"motion_high": {"max": -1}},
                    "max_error_positions": [peak("motion_high", 8, [0, 0])],
                }
            },
            {"quality_margins": [opposite_scope]},
            {"quality_margins": [wrong_limit]},
            {"quality_margins": [opposite_direction]},
            {"quality_margins": [{**probe_fail("motion_high", 8), "margin": -4}]},
            {
                "quality_failures": [probe_fail("motion_high", 8)],
                "fixed_probes": {"image_probe_summary": {"motion_high": {"max": 8}}},
            },
        ):
            with self.subTest(diagnostics=diagnostics):
                child = row("c002", "c001", 2, diagnostics=diagnostics)
                item = contrast_evidence(request(parent, child))["parent_transitions"][
                    0
                ]
                (finding,) = item["gate_comparisons"]
                self.assertEqual("not_retested", finding["status"])
                self.assertIsNone(finding["after"])

    def test_tied_probe_peaks_preserve_measurement_but_not_position(self):
        parent = row(
            "c001",
            "original",
            1,
            diagnostics={
                "quality_failures": [probe_fail("motion_high", 27)],
                "fixed_probes": {
                    "max_error_positions": [peak("motion_high", 27, [0, 0])]
                },
            },
        )
        child = row(
            "c002",
            "c001",
            2,
            diagnostics={
                "fixed_probes": {
                    "max_error_positions": [
                        peak("motion_high", 8, [0, 0]),
                        peak("motion_high", 8, [1, 1]),
                    ]
                },
            },
        )
        item = contrast_evidence(request(parent, child))["parent_transitions"][0]
        (finding,) = item["gate_comparisons"]
        self.assertEqual("recovered", finding["status"])
        self.assertEqual(
            {"before": [0, 0], "after": None, "status": "unknown"},
            finding["peak_positions"],
        )

    def test_reproducible_signed_gates_and_numeric_types(self):
        key = "motion_min_response"
        objective = {"external_probe_limits": {key: 1}}
        original = row(
            "original",
            actual=graph(),
            diagnostics={
                "fixed_probes": {"interventions": {key: 1.5}},
            },
        )
        a = row(
            "c001",
            "original",
            1,
            cost=float("nan"),
            error={"mae": True},
            diagnostics={
                "quality_failures": [
                    {"measure": f"probe.{key}", "limit": 1, "observed": -1}
                ],
                "fixed_probes": {"interventions": {key: -1}},
            },
        )
        result = contrast_evidence(request(a, original=original, objective=objective))
        gate = result["parent_transitions"][0]["gate_comparisons"][0]
        self.assertEqual("new_failure", gate["status"])
        self.assertEqual(
            ("min", 1.5, -1), (gate["direction"], gate["before"], gate["after"])
        )
        self.assertEqual(
            result,
            contrast_evidence(request(a, original=original, objective=objective)),
        )
        json.dumps(result, allow_nan=False)


if __name__ == "__main__":
    unittest.main()
