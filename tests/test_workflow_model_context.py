"""Validate that proposal-request planners only see approved group evidence."""

from copy import deepcopy
import json
import unittest

from benchmark.explore_ab import planner_b, planner_c
from ispopt.explore.engine import Engine, fingerprint, graph_delta
from ispopt.explore.planner import plan
from ispopt.workflow.hypothesis import design_evidence
from ispopt.workflow.model_context import model_state


def graph(body="return p[0];"):
    return {
        "version": 1,
        "output": "out",
        "nodes": [
            {
                "id": "stage",
                "kind": "map",
                "level": 0,
                "storage": "frame",
                "bits": 10,
                "body": body,
                "inputs": [{"source": "current"}],
            },
            {
                "id": "out",
                "kind": "map",
                "level": 0,
                "storage": "frame",
                "bits": 10,
                "body": "return p[0];",
                "inputs": [{"source": "stage"}],
            },
        ],
    }


def evaluation(cost):
    return {
        "passes": True,
        "exact": True,
        "cost": cost,
        "error": {"mae": 0, "max": 0, "p99": 0, "private_error": "PRIVATE_ERROR"},
        "diagnostics": {
            "diagnostic_error": "PRIVATE_DIAGNOSTIC",
            "worker_trace": {"summary": "PRIVATE_TRACE"},
            "resource_components": {
                "logic": 20,
                "memory": cost - 20,
                "private_reads": 12,
            },
            "resource": {
                "unit": "matf_arch_llvm_schedule_proxy_v1",
                "width": 128,
                "height": 64,
                "lanes": 2,
                "read_subcycles": 3,
                "cycles_per_frame_proxy": 5000,
                "cycle_budget": 7000,
                "peak_replicated_cache_bits": 1000,
                "source_read_ports_per_frame_buffer": {
                    "current": 2,
                    "private_input": 12,
                },
                "compilerLog": "PRIVATE_COMPILER",
                "stages": {
                    "stage": {
                        "points": 8192,
                        "weighted_logic_per_lane": 20,
                        "pipeline_fill_proxy": 2,
                        "read_ports_per_lane": {"current": 1},
                        "source_excerpt": "PRIVATE_STAGE_SOURCE",
                    },
                    "out": {
                        "points": 8192,
                        "weighted_logic_per_lane": 1,
                        "pipeline_fill_proxy": 2,
                        "read_ports_per_lane": {"stage": 1},
                    },
                    "PRIVATE_STAGE": {"points": 8192, "weighted_logic_per_lane": 10},
                },
                "caches": {
                    "stage": {
                        "policy": "frame",
                        "logical_bits": 1000,
                        "replicated_bits": 1000,
                        "copies": 1,
                        "rows": 64,
                        "lifetime": [0, 1],
                        "notes": "PRIVATE_CACHE_NOTE",
                    },
                },
            },
            "quality_failures": [
                {
                    "measure": "ghost_max",
                    "scope": "motion",
                    "observed": 2,
                    "limit": 1,
                    "debug": "PRIVATE_GATE",
                }
            ],
            "quality_margins": [
                {
                    "measure": "ghost_max",
                    "scope": "motion",
                    "observed": 2,
                    "limit": 1,
                    "margin": -1,
                },
                {"measure": "PRIVATE_MEASURE", "observed": 2, "limit": 1, "margin": -1},
                {"measure": "ghost_max", "observed": 2, "limit": 1},
            ],
            "fixed_probes": {
                "interventions": {"motion_min_response": 2, "private_probe": 7},
                "active_intervention_node": "stage",
                "max_error_positions": [
                    {
                        "probe": "motion_high",
                        "abs_error": 2,
                        "original": 10,
                        "candidate": 12,
                        "position_yx": [1, 0],
                        "comment": "PRIVATE_PROBE",
                    },
                    {"probe": "PRIVATE_PROBE_NAME", "abs_error": 2},
                ],
            },
            "counterexamples": [
                {
                    "scene": "motion",
                    "error": 2,
                    "original": 10,
                    "candidate": 12,
                    "position_yx": [1, 0],
                    "moving": True,
                    "sequence": "PRIVATE_SEQUENCE",
                },
                {"scene": ["PRIVATE_scene"], "error": 2},
            ],
            "node_signals": [
                {
                    "node": "stage",
                    "level": 0,
                    "mean": 11,
                    "max": 12,
                    "shape": [64, 128],
                    "debug_label": "PRIVATE_NODE",
                },
                {"node": "PRIVATE_NODE_NAME", "min": 7},
            ],
        },
    }


def ledger():
    original, changed = graph(), graph("return p[0] + 0; /* APPROVED_SOURCE */")
    baseline = {
        "id": "original",
        "status": "baseline",
        "category": "exact",
        "graph": original,
        "hash": fingerprint(original),
        "evaluation": evaluation(100),
    }
    row = {
        "id": "c001",
        "round": 1,
        "slot": 1,
        "parent": "original",
        "status": "scored",
        "category": "exact",
        "graph": changed,
        "hash": fingerprint(changed),
        "graph_delta": {**graph_delta(original, changed), "debug": "PRIVATE_DELTA"},
        "evaluation": evaluation(75),
        "hypothesis": "APPROVED_HYPOTHESIS",
        "reason": "PRIVATE_REASON",
        "message": "PRIVATE_MESSAGE",
        "error": "PRIVATE_EVALUATOR",
        "diagnostic_error": "PRIVATE_ROW_DIAGNOSTIC",
        "measurement": {"elapsedMs": 10, "private_log": "PRIVATE_WORKER_LOG"},
        "checks": {"PRIVATE_CHECK": 7},
        "historicalGates": {"previouslyFailed": 1, "passed": 1},
        "proposal": {
            "design": {
                "version": 1,
                "structure_family": "cache",
                "affected_paths": [["stage"]],
                "expected_delta": {
                    "logic": 0,
                    "memory": -25,
                    "traffic": None,
                    "total": -25,
                },
                "preserved_invariants": ["interface"],
                "falsifier": {"metric": "total_delta", "op": "ge", "threshold": -10},
            }
        },
    }
    row["designEvidence"] = design_evidence(row, baseline)
    error = {
        "id": "c002",
        "round": 2,
        "slot": 1,
        "parent": "c001",
        "status": "error",
        "category": "error",
        "graph": changed,
        "reason": "PRIVATE_FAILURE_DETAIL",
        "failure_guidance": {
            "code": "line_consumer_count",
            "locations": [
                {
                    "node": "stage",
                    "field": "storage",
                    "source_excerpt": "PRIVATE_EXCERPT",
                },
                {"node": "PRIVATE_NODE", "field": "body"},
            ],
            "declared_consumer_paths": [
                {
                    "node": "out",
                    "kind": "map",
                    "storage": "frame",
                    "private": "PRIVATE_PATH",
                },
            ],
            "advice": "PRIVATE_ADVICE",
        },
    }
    future = {**row, "id": "c003", "round": 3, "hypothesis": "PRIVATE_FUTURE"}
    return {
        "task": "fixture",
        "objective": {
            "selection": "exact-preferred",
            "description": "APPROVED_RULE",
            "graph": {
                "input_frames": ["current"],
                "rules": {
                    "rounding": "integer",
                    "stderr": "PRIVATE_GRAPH_RULE",
                },
            },
            "quality_limits": {"ghost_max": 1},
            "external_probe_limits": {"motion_min_response": 2},
            "development": {"scenes": ["motion"], "seed": "PRIVATE_DEV_SEED"},
            "assurance": {"private": "PRIVATE_ASSURANCE"},
            "qualification": {"id": "PRIVATE_QUALIFICATION"},
            "holdout": {"seed": "PRIVATE_HOLDOUT"},
        },
        "rounds": [{"round": 1, "provider": "PRIVATE_HISTORICAL_PLAN"}, {"round": 2}],
        "limits": {"rounds": 3, "batch": 1, "private": "PRIVATE_BUDGET"},
        "baseline": baseline,
        "attempts": [row, error, future],
        "audit": "PRIVATE_AUDIT",
    }


class ModelContextTests(unittest.TestCase):
    def test_projection_removes_private_records_and_copies_authorized_graph(self):
        original = ledger()
        before = deepcopy(original)
        cleaned = model_state(original)
        self.assertEqual(original, before)
        self.assertEqual([r["id"] for r in cleaned["attempts"]], ["c001", "c002"])
        self.assertEqual(cleaned["rounds"], [None, None])
        result = json.dumps(cleaned)
        self.assertNotIn("PRIVATE_", result)
        self.assertIn("APPROVED_SOURCE", result)
        self.assertIn("APPROVED_HYPOTHESIS", result)
        self.assertEqual(
            cleaned["attempts"][0]["designEvidence"],
            before["attempts"][0]["designEvidence"],
        )
        cleaned["attempts"][0]["graph"]["nodes"][0]["body"] = (
            "changed on the caller side"
        )
        self.assertEqual(original, before)

    def test_failure_projection_uses_known_code_with_bounded_locations(self):
        original = ledger()
        bounded = model_state(original)["attempts"][1]["failure_guidance"]
        self.assertEqual(
            bounded,
            {
                "code": "line_consumer_count",
                "locations": [{"node": "stage", "field": "storage"}],
                "declared_consumer_paths": [
                    {"node": "out", "kind": "map", "storage": "frame"}
                ],
            },
        )
        row = original["attempts"][1]
        row["failure_guidance"] = {"code": "PRIVATE_RAW_CODE"}
        row["reason"] = (
            "stage: returned value outside declared sample range ; PRIVATE_LOG"
        )
        failure = model_state(original)["attempts"][1]["failure_guidance"]
        self.assertEqual(
            failure,
            {
                "code": "declared_range",
                "locations": [{"node": "stage", "field": "bits"}],
            },
        )

    def test_core_and_structural_planners_retain_controlled_resources_probes_and_gates(
        self,
    ):
        for planner in (plan, planner_b.plan, planner_c.plan):
            with self.subTest(planner=planner.__module__):
                request = Engine(".", None, planner)._request(model_state(ledger()))
                encoded = json.dumps(request)
                self.assertNotIn("PRIVATE_", encoded)
                self.assertIn("ghost_max", encoded)
                self.assertIn("line_consumer_count", encoded)
                self.assertTrue(request["plan"]["slots"])
                history = request["context"]["history"][0]
                diagnostics = history["evaluation"]["diagnostics"]
                self.assertEqual(
                    diagnostics["fixed_probes"]["interventions"],
                    {"motion_min_response": 2},
                )
                self.assertEqual(diagnostics["node_signals"][0]["node"], "stage")
                self.assertIs(diagnostics["counterexamples"][0]["moving"], True)
                self.assertEqual(diagnostics["quality_margins"][0]["margin"], -1)

    def test_invalid_design_payload_cannot_add_raw_fields_to_projected_state(self):
        raw = ledger()
        raw["attempts"][0]["designEvidence"]["private_note"] = "PRIVATE_META"
        projected = model_state(raw)
        self.assertNotIn("designEvidence", projected["attempts"][0])
        self.assertNotIn("PRIVATE_META", json.dumps(projected))

    def test_unscored_slot_without_proposal_only_reports_fixed_failure_code(self):
        raw = ledger()
        raw["attempts"][1] = {
            "id": "c002",
            "round": 2,
            "slot": 1,
            "status": "invalid",
            "category": "invalid",
            "reason": "PRIVATE_UNPARSED_PROVIDER_RESPONSE",
        }
        projected = model_state(raw)
        row = projected["attempts"][1]
        self.assertEqual(
            row["failure_guidance"], {"code": "invalid_proposal", "locations": []}
        )
        self.assertNotIn("proposal", row)
        self.assertNotIn("evaluation", row)
        request = Engine(".", None, plan)._request(projected)
        self.assertEqual(request["context"]["history"][1]["evaluation"], {})
        self.assertNotIn("PRIVATE_UNPARSED_PROVIDER_RESPONSE", json.dumps(request))


if __name__ == "__main__":
    unittest.main()
