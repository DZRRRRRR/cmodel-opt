import json
import unittest

from benchmark.explore_ab.planner_b import _cuts, _peak_relief, _stage_cycles, plan


def graph():
    def node(name, source, **kwargs):
        return {
            "id": name,
            "inputs": [{"source": source}],
            "body": "return p[0];",
            **kwargs,
        }

    return {
        "output": "out",
        "nodes": [
            node("wide", "current", bits=16, signed=True, storage="frame"),
            node("first", "wide", storage="line"),
            node("fine", "reference", level=0),
            node("combine", "fine", storage="inline"),
            node("join", "combine", storage="frame"),
            node("out", "first", storage="frame"),
        ],
    }


def evaluation(cost=100, **diagnostics):
    return {
        "passes": True,
        "exact": True,
        "cost": cost,
        "error": {"mae": 0, "max": 0},
        "diagnostics": {
            "resource_components": {"memory": 60, "logic": 32, "routing": 8},
            **diagnostics,
        },
    }


def row(ident, cost=100, **diagnostics):
    return {
        "id": ident,
        "graph": graph(),
        "evaluation": evaluation(cost, **diagnostics),
    }


def phase_row(ident, cost, source, target):
    trial = row(ident, cost)
    trial["graph"]["nodes"][-1]["inputs"].append({"source": "join"})
    for node in trial["graph"]["nodes"]:
        if node["id"] == source:
            node["body"] = "int d=1+p[0]; return (p[0]>>1)/d;"
    trial["evaluation"]["diagnostics"]["resource"] = {
        "caches": {
            source: {"lifetime": [0, 1], "replicated_bits": 120, "copies": 2},
        },
        "stages": {
            target: {"weighted_logic_per_lane": 5, "read_ports_per_lane": {source: 2}},
            "join": {"weighted_logic_per_lane": 20, "read_ports_per_lane": {"fine": 1}},
        },
        "peak_replicated_cache_bits": 120,
    }
    return trial


class PlannerBTest(unittest.TestCase):
    def test_marginal_cache_impact_uses_peak_not_total_size(self):
        caches = {
            "big": {"lifetime": [0, 0], "replicated_bits": 70},
            "overlap_one": {"lifetime": [1, 3], "replicated_bits": 55},
            "overlap_two": {"lifetime": [2, 3], "replicated_bits": 45},
            "late": {"lifetime": [4, 7], "replicated_bits": 80},
        }
        self.assertEqual(
            {"big": 0, "overlap_one": 20, "overlap_two": 20, "late": 0},
            _peak_relief(caches),
        )

    def test_two_slots_choose_independent_core_and_source_evidence(self):
        baseline = phase_row("original", 100, "wide", "first")
        result = plan({"baseline": baseline, "slots": 2})
        json.dumps(result, allow_nan=False)
        anchor, other = result["slots"]
        self.assertEqual(("anchor", "wide"), (anchor["lane"], anchor["cut"]["node"]))
        self.assertEqual(("explore", "join"), (other["lane"], other["cut"]["node"]))
        self.assertEqual(["first", "wide"], other["prior_slot_footprint"])
        self.assertEqual([-32768, 32767], anchor["cut"]["declared_bounds"])
        self.assertEqual(
            ["d"], anchor["cut"]["source_observations"]["divisor_identifiers"]
        )
        self.assertEqual("measured", anchor["cut"]["consumer_basis"])

    def test_fewer_lanes_account_for_reduced_shape_and_input_refill(self):
        candidate = row("original")
        candidate["graph"]["nodes"][2]["level"] = 1
        nodes = {
            "wide": {"level": 0, "kind": "map"},
            "fine": {"level": 1, "kind": "map"},
        }
        resource = {
            "width": 16,
            "height": 8,
            "read_subcycles": 2,
            "lanes": 2,
            "cycle_budget": 250,
            "source_read_ports_per_frame_buffer": {"current": 2},
            "stages": {
                "wide": {
                    "pipeline_fill_proxy": 1,
                    "weighted_logic_per_lane": 8,
                    "read_ports_per_lane": {"current": 3},
                },
                "fine": {"pipeline_fill_proxy": 1, "weighted_logic_per_lane": 5},
            },
        }
        candidate["graph"]["nodes"][-1]["inputs"].append({"source": "join"})
        candidate["evaluation"]["diagnostics"]["resource"] = resource
        self.assertEqual(460, _stage_cycles(resource, nodes, 1))
        self.assertEqual(68, _stage_cycles(resource, nodes, 1, skip="wide"))
        cuts = {cut["node"]: cut for cut in _cuts(candidate, candidate["graph"])}
        self.assertIn("lane_threshold", cuts["wide"])
        self.assertNotIn("lane_threshold", cuts["fine"])

    def test_preserve_measured_leader_and_repair_one_low_cost_near_miss(self):
        baseline = phase_row("original", 120, "wide", "first")
        leader = phase_row("c001", 80, "wide", "first")
        failed = row(
            "c002",
            20,
            quality_failures=[
                {"measure": "probe.reference_min_response", "observed": 9, "limit": 10},
            ],
        )
        failed.update(
            category="quality_failed",
            parent="c001",
            graph_delta={"changed_nodes": {"join": ["body"]}},
        )
        failed["evaluation"]["passes"] = False
        result = plan(
            {
                "baseline": baseline,
                "history": [leader, failed],
                "parents": [leader, failed],
                "slots": 2,
            }
        )
        self.assertEqual(["c001", "c002"], result["recommended_parents"])
        self.assertEqual(
            ["anchor", "repair"], [slot["lane"] for slot in result["slots"]]
        )
        self.assertEqual(
            -0.1, result["slots"][1]["cut"]["gates"][0]["normalized_slack"]
        )

    def test_repeated_width_failure_rotates_second_slot(self):
        baseline = phase_row("original", 100, "wide", "first")
        history = [
            {
                "id": ident,
                "parent": "original",
                "category": "error",
                "reason": "wide: returned value outside declared sample range",
                "graph_delta": {"changed_nodes": {"wide": ["bits", "body"]}},
            }
            for ident in ("c001", "c002")
        ]
        result = plan({"baseline": baseline, "history": history, "slots": 2})
        self.assertEqual({"declared_range": 2}, result["diagnosis"]["recent_blockers"])
        self.assertEqual(
            ["anchor", "pivot"], [slot["lane"] for slot in result["slots"]]
        )
        self.assertNotIn("wide", result["slots"][1]["cut"]["node"] or "")

    def test_empty_budget_and_resource_less_task(self):
        candidate = row("original")
        result = plan({"baseline": candidate, "slots": 2, "remaining": {"slots": 0}})
        self.assertEqual([], result["slots"])
        default = plan({"baseline": candidate, "slots": 2})
        self.assertEqual("declared", default["slots"][0]["cut"]["consumer_basis"])
