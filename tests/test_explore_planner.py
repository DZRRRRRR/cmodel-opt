import json
import unittest

from ispopt.explore.planner import plan


def row(ident, cost, category="exact", **kwargs):
    diagnostics = kwargs.pop("diagnostics", {})
    return {
        "id": ident,
        "parent": kwargs.pop("parent", "original"),
        "category": category,
        "graph_hash": kwargs.pop("graph_hash", ident),
        "evaluation": {
            "passes": category in ("exact", "bounded"),
            "exact": category == "exact",
            "cost": cost,
            "error": kwargs.pop("error", {"mae": 0, "p99": 0, "max": 0}),
            "diagnostics": {
                "resource_components": kwargs.pop(
                    "components", {"memory": 60, "logic": 30, "routing": 10}
                ),
                **diagnostics,
            },
        },
        **kwargs,
    }


def gate(measure, observed, limit, **kwargs):
    return {"measure": measure, "observed": observed, "limit": limit, **kwargs}


def context(history=(), slots=2, rounds=3):
    graph = {
        "version": 1,
        "nodes": [
            {"id": "dead", "inputs": [{"source": "current"}]},
            {
                "id": "mix",
                "level": 1,
                "storage": "line",
                "inputs": [
                    {"source": "current"},
                    {"source": "reference"},
                ],
            },
            {"id": "out", "inputs": [{"source": "mix"}]},
        ],
        "output": "out",
    }
    return {
        "baseline": row("original", 100, graph=graph),
        "objective": {"selection": "exact-preferred"},
        "history": list(history),
        "remaining": {"rounds": rounds, "slots": rounds * slots},
        "slots": slots,
    }


class PlannerTests(unittest.TestCase):
    def test_empty_history_divides_slots_and_traces_active_graph(self):
        result = plan(context())
        json.dumps(result, allow_nan=False)
        self.assertEqual(["original"], result["recommended_parents"])
        self.assertEqual(["exact", "structural"], [s["lane"] for s in result["slots"]])
        self.assertEqual(
            ["memory", "logic"], [s["focus_component"] for s in result["slots"]]
        )
        topology = result["evidence"]["original_topology"]
        self.assertEqual(
            ["mix", "out"], [node["id"] for node in topology["active_nodes"]]
        )
        self.assertEqual(
            ["current", "reference"], topology["active_nodes"][0]["sources"]
        )
        self.assertEqual(["out"], topology["active_nodes"][0]["consumers"])
        self.assertIn("arbitrary valid DAG", result["instructions"])

    def test_empty_budget_returns_no_slots(self):
        result = plan(context(slots=0, rounds=0))
        self.assertEqual([], result["slots"])
        self.assertEqual([], result["recommended_parents"])

    def test_frontier_retains_exact_and_quality_cost_tradeoffs(self):
        history = [
            row("c001", 72),
            row("c002", 62, "bounded", error={"mae": 0.2, "max": 8}),
            row("c003", 54, "bounded", error={"mae": 0.4, "max": 11}),
            row("c004", 65, "bounded", error={"mae": 0.3, "max": 9}),
        ]
        result = plan(context(history))
        self.assertEqual(
            ["c003", "c002", "c001"], result["diagnosis"]["quality_cost_frontier"]
        )
        self.assertEqual(["c001"], result["diagnosis"]["exact_frontier"])
        self.assertEqual("c001", result["slots"][0]["parent"])

    def test_repair_uses_failure_direction_cost_savings_and_witness(self):
        history = [
            row("c001", 64, components={"memory": 30, "logic": 25}),
            row(
                "c002",
                37,
                "quality_failed",
                parent="c001",
                components={"memory": 6, "logic": 32},
                diagnostics={
                    "quality_failures": [
                        gate("probe.static_reference_min_response", 0.43, 0.5)
                    ],
                    "quality_margins": [gate("gate", 0.3, 0.5, scope="edge")],
                    "counterexamples": [
                        {
                            "scene": "edge",
                            "error": 4,
                            "original": 401,
                            "candidate": 405,
                            "pair_index": 5,
                            "position_yx": [3, 7],
                            "current": 419,
                        }
                    ],
                },
                graph_delta={"changed": ["out"]},
            ),
            row(
                "c003",
                31,
                "quality_failed",
                diagnostics={
                    "quality_failures": [gate("probe.flash_max_response", 3.0, 2.0)],
                },
            ),
            row(
                "c004",
                67,
                "quality_failed",
                diagnostics={
                    "quality_failures": [gate("probe.flash_max_response", 2.01, 2.0)],
                },
            ),
        ]
        result = plan(context(history))
        self.assertEqual("c002", result["diagnosis"]["repair_parent"])
        self.assertEqual("repair", result["slots"][1]["lane"])
        near = next(
            d for d in result["evidence"]["selected_history"] if d["id"] == "c002"
        )
        self.assertEqual(
            {"memory": -24, "logic": 7, "total": -27}, near["relative_to_parent"]
        )
        self.assertEqual("min", near["quality_failures"][0]["direction"])
        self.assertAlmostEqual(-0.14, near["quality_failures"][0]["normalized_slack"])
        self.assertEqual("edge", near["tightest_gates"][0]["scope"])
        self.assertEqual(
            [{"scene": "edge", "error": 4, "original": 401, "candidate": 405}],
            near["counterexamples"],
        )
        self.assertEqual({"changed": ["out"]}, near["graph_delta"])

    def test_failed_descendant_redirects_to_new_evidence(self):
        fail = {"quality_failures": [gate("edge", 13, 12)]}
        parent = row("c001", 36, "quality_failed", diagnostics=fail)
        child = row("c002", 38, "quality_failed", diagnostics=fail, parent="c001")
        result = plan(context([parent, child]))
        self.assertEqual("c002", result["diagnosis"]["repair_parent"])
        self.assertEqual(["edge"], result["diagnosis"]["repeated_failed_gates"])

    def test_duplicate_and_invalid_trigger_a_pivot(self):
        history = [
            row("c001", 87),
            row("c002", None, "duplicate", duplicate_of="c001"),
            row("c003", None, "invalid", error={}),
        ]
        history[-1]["error"] = "unsupported C instruction"
        result = plan(context(history))
        self.assertEqual(["exact", "pivot"], [s["lane"] for s in result["slots"]])
        self.assertEqual(["c001"], result["recommended_parents"])
        self.assertTrue(result["diagnosis"]["low_novelty_or_invalidity"])
        self.assertEqual(
            "unsupported C instruction",
            result["evidence"]["selected_history"][-1]["evaluation_error"],
        )
        self.assertEqual("pivot", plan(context(history, slots=1))["slots"][0]["lane"])

    def test_memory_retains_old_good_branch_and_only_compact_recent_history(self):
        history = [row("c001", 80)] + [
            row(f"c{i:03}", 25, "exact", graph_hash="c001", hypothesis="x" * 1000)
            for i in range(2, 43)
        ]
        result = plan(context(history))
        json.dumps(result, allow_nan=False)
        self.assertEqual("c001", result["diagnosis"]["best_exact"])
        retained = result["evidence"]["selected_history"]
        self.assertEqual(
            ["c001", "c039", "c040", "c041", "c042"], [r["id"] for r in retained]
        )
        self.assertLessEqual(max(len(r.get("hypothesis", "")) for r in retained), 420)

    def test_final_round_prefers_validated_headroom_over_open_search(self):
        tight = {"quality_margins": [gate("edge", 11.8, 12)]}
        spare = {"quality_margins": [gate("edge", 8, 12)]}
        history = [
            row("c001", 82),
            row("c002", 43, "bounded", error={"max": 7}, diagnostics=tight),
            row("c003", 51, "bounded", error={"max": 8}, diagnostics=spare),
        ]
        result = plan(context(history, rounds=1))
        self.assertEqual(["exact", "bounded"], [s["lane"] for s in result["slots"]])
        self.assertEqual("c003", result["slots"][1]["parent"])
        self.assertEqual("c002", result["diagnosis"]["lowest_cost_pass"])
