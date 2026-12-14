import json
import unittest

from benchmark.explore_ab.planner_c import plan


def trial(name="original", score=100, *, parent=None, exact=True, lanes=2):
    def node(name, sources, level=0):
        return {
            "id": name,
            "level": level,
            "inputs": [{"source": source} for source in sources],
        }

    graph = {
        "output": "out",
        "nodes": [
            node("samples", ["current", "reference"], 1),
            node("detail", ["current"]),
            node("model", ["samples"], 1),
            node("reconstruct", ["detail", "model"]),
            node("out", ["reconstruct"]),
            node("unused", ["reference"]),
        ],
    }
    evaluation = {
        "cost": score,
        "passes": True,
        "exact": exact,
        "error": {"mae": 0},
        "diagnostics": {
            "resource_components": {"memory": 55, "logic": 30},
            "resource": {
                "lanes": lanes,
                "cycle_budget": 100000,
                "peak_replicated_cache_bits": 180,
                "stages": {
                    "model": {
                        "weighted_logic_per_lane": 20,
                        "read_ports_per_lane": {"samples": 1},
                    },
                    "reconstruct": {
                        "weighted_logic_per_lane": 30,
                        "read_ports_per_lane": {"model": 3},
                    },
                    "unused": {"weighted_logic_per_lane": 2000},
                },
                "caches": {
                    "samples": {
                        "lifetime": [0, 1],
                        "replicated_bits": 100,
                        "copies": 2,
                    },
                    "model": {"lifetime": [1, 2], "replicated_bits": 80, "copies": 1},
                },
            },
        },
    }
    return {"id": name, "parent": parent, "graph": graph, "evaluation": evaluation}


class PlannerCTests(unittest.TestCase):
    def test_both_roles_have_end_to_end_paths_and_known_interfaces(self):
        result = plan({"baseline": trial(), "slots": 2})
        json.dumps(result, allow_nan=False)
        self.assertEqual(
            ["refactor", "reinvent"], [slot["lane"] for slot in result["slots"]]
        )
        for slot in result["slots"]:
            route = slot["route"]
            self.assertEqual("out", route["path"][-1])
            self.assertIn(route["path"][0], ("current", "reference"))
            self.assertNotIn("unused", route["path"])
            self.assertGreater(len(route["linked_stages"]), 1)
        cut = result["slots"][1]["route"]
        model = next(i for i in cut["interfaces"] if i["node"] == "model")
        self.assertEqual(["reconstruct"], model["cross_level"])
        self.assertEqual(["reconstruct"], model["physical_consumers"])

    def test_measured_leader_and_negative_parent_delta(self):
        original = trial()
        leader = trial("c001", 60, parent="original", exact=False)
        regression = trial("c002", 80, parent="c001", lanes=3)
        regression["graph_delta"] = {"changed_nodes": {"model": ["body"]}}
        regression["evaluation"]["diagnostics"]["resource_components"]["logic"] = 50
        info = {
            "baseline": original,
            "history": [leader, regression],
            "parents": [leader, regression],
            "slots": 2,
            "objective": {"selection": "cheapest"},
        }
        result = plan(info)
        self.assertEqual("c001", result["slots"][0]["parent"])
        obs = result["evidence"]["measured_transitions"][-1]
        self.assertEqual(20, obs["measured_change"]["total"])
        self.assertEqual(20, obs["measured_change"]["logic"])
        self.assertEqual(1, obs["measured_change"]["lanes"])
        self.assertEqual(
            {"model": 1}, result["diagnosis"]["nodes_in_non_improving_edits"]
        )

    def test_preflight_and_missing_measurements_remain_visible(self):
        original = trial()
        original["evaluation"]["diagnostics"] = {}
        history = [
            {"id": "c001", "category": "duplicate", "duplicate_of": "original"},
            {
                "id": "c002",
                "category": "invalid",
                "reason": "ValueError: x: graph sources must be declared earlier",
            },
        ]
        result = plan({"baseline": original, "history": history, "slots": 2})
        outcomes = result["evidence"]["measured_transitions"]
        self.assertEqual("No distinct normalized graph.", outcomes[0]["issue"])
        self.assertEqual(
            "Producer order or undeclared dependency.", outcomes[1]["issue"]
        )
        self.assertIn("ordered p[i]", result["instructions"])
        self.assertEqual(["original"], result["recommended_parents"])

    def test_respects_remaining_slot_budget(self):
        result = plan({"baseline": trial(), "slots": 2, "remaining": {"slots": 0}})
        self.assertEqual([], result["slots"])
        self.assertEqual([], result["recommended_parents"])
