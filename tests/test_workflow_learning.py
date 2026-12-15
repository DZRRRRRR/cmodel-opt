"""Exercise development learning with synthetic ledgers and a frozen graph."""

from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from ispopt.explore.engine import atomic_write, graph_delta
from ispopt.workflow.guidance import enrich_request
from ispopt.workflow.learning import (
    development_memory,
    frontier_archive,
    markdown,
    operator_contracts,
    replay,
)


def graph(body="return p[0];", storage="frame"):
    return {
        "output": "out",
        "nodes": [
            {"id": "point", "inputs": ["current"], "body": body, "storage": storage},
            {
                "id": "out",
                "inputs": ["point"],
                "body": "return p[0];",
                "storage": "frame",
            },
        ],
    }


ORIGINAL = graph()
CHANGED = graph("return (p[0] * 2) >> 1; // PRIVATE_C_BODY", "line")
OWNER_CARDS = {
    "version": 1,
    "cards": [
        {
            "id": "point_rounding",
            "revision": 2,
            "nodes": ["point", "absent"],
            "scope": "The project point stage",
            "ports": ["Ordered p[0] is the current sample."],
            "invariants": ["Preserve the declared sample range."],
            "evidence": ["original.c"],
            "limits": ["Valid for the project bit depth."],
            "private": "PRIVATE_UNAUTHORIZED_CARD_FIELD",
        },
        {
            "id": "unmatched",
            "revision": 1,
            "nodes": ["absent"],
            "scope": "PRIVATE_UNMATCHED_CARD",
            "ports": ["Port"],
            "invariants": ["Invariant"],
            "evidence": ["Source"],
            "limits": ["Limit"],
        },
    ],
}


def attempt(number, cost, *, category="exact", parent="original", mae=0):
    identifier = "original" if number == 0 else f"c{number:03d}"
    return {
        "id": identifier,
        "round": number,
        "slot": 1,
        "parent": parent,
        "category": category,
        "status": "scored",
        "graph": deepcopy(CHANGED if number else ORIGINAL),
        "graph_delta": graph_delta(ORIGINAL, CHANGED) if number else {},
        "evaluation": {
            "cost": cost,
            "passes": category in {"exact", "bounded"},
            "exact": category == "exact",
            "error": {"mae": mae},
            "diagnostics": {"resource_components": {"memory": cost - 10, "logic": 10}},
        },
    }


def failure(number, error):
    row = attempt(number, 30, category="quality_failed")
    row.update(
        reason="PRIVATE_RAW_REASON",
        hypothesis="PRIVATE_HYPOTHESIS",
        audit={"value": "PRIVATE_AUDIT_MARKER"},
    )
    diagnostics = row["evaluation"]["diagnostics"]
    gate = {"measure": "ghost_max", "scope": "motion", "observed": error, "limit": 8}
    diagnostics["quality_failures"] = [gate, dict(gate)]
    diagnostics["counterexamples"] = [
        {"scene": "motion", "error": error, "reason": "PRIVATE_WITNESS_TEXT"}
    ]
    return row


def context(rows, round_number=10):
    return {
        "task": "fixture",
        "objective": {
            "selection": "cheapest",
            "operator_contracts": deepcopy(OWNER_CARDS),
        },
        "baseline": attempt(0, 100),
        "history": rows,
        "parents": rows,
        "round": round_number,
        "remaining": {"rounds": 2, "slots": 2},
    }


class LearningTests(unittest.TestCase):
    def test_full_archive_keeps_complete_prefixes_ties_and_missing_axis_cohorts(self):
        def public(index, cost, *, category="exact", mae=0, memory=45):
            return {
                "id": f"c{index:03}",
                "round": (index - 1) // 3 + 1,
                "slot": (index - 1) % 3 + 1,
                "category": category,
                "evaluation": {
                    "cost": cost,
                    "passes": category in ("exact", "bounded"),
                    "exact": category == "exact",
                    "error": {"mae": mae, "p99": mae, "max": mae},
                    "resources": {
                        "logic": 10,
                        **({"memory": memory} if memory is not None else {}),
                    },
                },
            }

        rows = [
            public(1, 90, memory=50),
            public(2, 85, memory=55),
            public(3, 80, category="bounded", mae=1),
            public(4, 80),
            public(5, 80),
            public(6, 90, memory=None),
            public(7, 70, category="bounded", mae=2),
            public(8, 70, category="bounded", mae=1),
            public(9, 1, category="quality_failed", mae=9),
        ]
        rows[5]["evaluation"]["error"].pop("p99")
        group = {
            "attempts": rows,
            "attempted": len(rows),
            "completed_rounds": 3,
            "rounds": [{"round": i} for i in range(1, 4)],
            "baseline_cost": 100,
        }
        archive = frontier_archive(group)
        self.assertEqual(archive, json.loads(json.dumps(archive, allow_nan=False)))
        self.assertEqual(archive["budget"], {"rounds": 3, "batch": 3})
        first, second, final = archive["rounds"]
        self.assertEqual([row["attempts_seen"] for row in archive["rounds"]], [3, 6, 9])
        first_exact = first["lanes"]["sample_exact"]
        self.assertEqual(first_exact["cohorts"][0]["members"], ["c001", "c002"])
        second_exact = second["lanes"]["sample_exact"]
        self.assertEqual(second_exact["frontier_count"], 3)
        self.assertEqual(
            {tuple(row["members"]) for row in second_exact["cohorts"]},
            {("c004", "c005"), ("c006",)},
        )
        self.assertIn("proxy.memory", archive["observations"]["c006"]["missing_axes"])
        self.assertIn("error.p99", archive["observations"]["c006"]["missing_axes"])
        self.assertEqual(
            final["lanes"]["bounded_quality"]["cohorts"][0]["members"], ["c008"]
        )
        self.assertIsNone(archive["observations"]["c009"]["lane"])
        self.assertEqual(
            final["lock_routes"]["exact_preferred"],
            {
                "selected": "c004",
                "ties_before_id": ["c004", "c005"],
            },
        )
        self.assertEqual(final["lock_routes"]["cheapest"]["selected"], "c008")
        self.assertEqual(final, archive["final"])

    def test_archive_rejects_partial_or_unordered_slots_and_keeps_original_fallback(
        self,
    ):
        row = {
            "id": "c001",
            "round": 1,
            "slot": 1,
            "category": "exact",
            "evaluation": {
                "passes": True,
                "exact": True,
                "cost": 100,
                "error": {"mae": 0},
            },
        }
        group = {
            "attempts": [row],
            "attempted": 1,
            "completed_rounds": 1,
            "rounds": [{"round": 1}],
            "baseline_cost": 100,
        }
        self.assertEqual(
            frontier_archive(group)["final"]["lock_routes"]["cheapest"],
            {
                "selected": "original",
                "ties_before_id": [],
            },
        )
        with self.assertRaisesRegex(ValueError, "full frozen"):
            frontier_archive({**group, "rounds": [{"round": 1}, {"round": 2}]})
        with self.assertRaisesRegex(ValueError, "consecutive"):
            frontier_archive({**group, "attempts": [{**row, "slot": 2}]})

    def test_model_feedback_prioritizes_falsified_hypotheses_and_numeric_direction_errors(
        self,
    ):
        def result(number, status, observed, expected, actual):
            row = attempt(number, cost=95)
            row["designEvidence"] = {
                "version": 1,
                "scope": "development_actual_parent",
                "structure_family": "cache",
                "expected_delta": {"total": expected},
                "observed_delta": {"total": actual},
                "falsifier": {"metric": "total_delta", "op": "ge", "threshold": 2},
                "falsifier_result": {"status": status, "observed": observed},
                "design_hash": "PRIVATE_HASH",
                "path_hashes": ["PRIVATE_GRAPH"],
                "explanation": "PRIVATE_TEXT",
            }
            return row

        rows = [
            result(1, "falsified", 4, -20, 4),
            result(2, "not_falsified", 1, -12, 1),
            result(3, "unmeasured", None, -10, None),
            result(4, "falsified", 40, -3, 40),
        ]
        summary = development_memory(context(rows, round_number=4))[
            "hypothesis_feedback"
        ]
        self.assertEqual(
            summary["outcomes"],
            {
                "falsified": 1,
                "not_falsified": 1,
                "unmeasured": 1,
            },
        )
        self.assertEqual(summary["direction_mismatch_counts"], {"total": 2})
        self.assertEqual(
            [row["attempt"] for row in summary["examples"]], ["c001", "c002"]
        )
        first = summary["examples"][0]
        self.assertEqual(
            first["direction_mismatches"],
            [
                {"term": "total", "expected": -20, "observed": 4},
            ],
        )
        self.assertEqual(first["falsifier"]["status"], "falsified")
        self.assertNotIn("PRIVATE", json.dumps(summary))

    def test_bounded_memory_counts_gates_once_per_attempt_and_keeps_causal_scope(self):
        first, second = failure(1, 10), failure(2, 11)
        exact = attempt(3, 91)
        duplicate = {
            "id": "c004",
            "round": 4,
            "status": "duplicate",
            "category": "duplicate",
            "parent": "original",
            "duplicate_of": "c003",
        }
        bounded = attempt(5, 65, category="bounded", parent="c003", mae=0.1)
        future = attempt(6, 1)
        memory = development_memory(
            context([first, second, exact, duplicate, bounded, future], 6)
        )
        self.assertEqual(memory["attempts_in_context"], 5)
        self.assertEqual(
            memory["category_counts"],
            {
                "bounded": 1,
                "duplicate": 1,
                "exact": 1,
                "quality_failed": 2,
            },
        )
        repeats = memory["repeated_development_gates"]
        self.assertEqual(
            repeats,
            [
                {
                    "measure": "ghost_max",
                    "scope": "motion",
                    "attempt_count": 2,
                    "latest_attempts": ["c001", "c002"],
                }
            ],
        )
        self.assertEqual(
            memory["failure_evidence_coverage"]["quality_failures_with_witness"], 2
        )
        examples = {row["attempt"]: row for row in memory["examples"]}
        self.assertNotIn("c006", examples)
        self.assertEqual(examples["c004"]["duplicate_of"], "c003")
        self.assertIsNone(examples["c004"]["cost"])
        self.assertEqual(examples["c005"]["relative_to_parent"]["proxy_delta"], -26)
        self.assertEqual(
            examples["c005"]["relative_to_original"]["proxy_saving_fraction"], 0.35
        )
        self.assertEqual(
            examples["c003"]["mechanism"]["cache_transitions"],
            [
                {"node": "point", "from": "frame", "to": "line"},
            ],
        )
        self.assertIn(
            "shift",
            examples["c003"]["mechanism"]["arithmetic_syntax"][0]["added_syntax"],
        )
        self.assertNotIn("PRIVATE", str(memory))

    def test_pareto_compares_only_passing_candidates_with_the_same_measured_axes(self):
        rows = [
            attempt(1, 51, category="bounded", mae=2),
            attempt(2, 41, category="bounded", mae=3),
            attempt(3, 61, category="bounded", mae=4),
            attempt(4, 75, category="bounded", mae=6),
            attempt(5, 2, category="quality_failed"),
        ]
        rows[3]["evaluation"]["diagnostics"]["resource_components"]["routing"] = 4
        pareto = development_memory(context(rows))["lanes"]["bounded_quality"][
            "context_pareto"
        ]
        self.assertEqual(pareto["comparable_axis_sets"], 2)
        self.assertEqual(pareto["frontier_count"], 3)
        self.assertEqual(
            [p["attempt"] for p in pareto["members_by_proxy_cost"]],
            [
                "c002",
                "c001",
                "c004",
            ],
        )

    def test_owner_card_revision_and_node_matching_bound_the_outbound_payload(self):
        data = {"context": context([]), "slots": 1, "plan": {}}
        original = deepcopy(data)
        enhanced = enrich_request(data)
        self.assertEqual(data, original)
        self.assertNotIn("operator_contracts", enhanced["context"]["objective"])
        cards = enhanced["plan"]["operator_contracts"]
        self.assertEqual(cards["source"], "frozen_project_objective")
        self.assertEqual(
            [(card["id"], card["revision"], card["nodes"]) for card in cards["cards"]],
            [("point_rounding", 2, ["point"])],
        )
        self.assertNotIn("PRIVATE", str(enhanced["plan"]))
        data["context"]["objective"]["operator_contracts"]["version"] = True
        self.assertNotIn("operator_contracts", enrich_request(data)["plan"])

    def test_builtin_cards_are_bound_to_the_normalized_original_graph(self):
        from benchmark.matf_arch.graph import validate
        from ispopt.explore.engine import read_json

        source = (
            Path(__file__).resolve().parents[1] / "benchmark/matf_arch/original.json"
        )
        original = validate(read_json(source))
        for node in original["nodes"]:
            node["body"] = node["body"].strip()
        data = {
            "task": "matf-arch",
            "objective": {},
            "parents": [],
            "baseline": {"graph": original},
        }
        self.assertEqual(operator_contracts(data)["source"], "frozen_matf_original")
        original["nodes"][0]["body"] = "return p[0];"
        self.assertIsNone(operator_contracts(data))

    def replay_fixture(self, run, *, phase, complete=2, direct=False):
        strategy = "direct" if direct else "released"
        identifier = "direct-01" if direct else "system-01"
        data = context([])
        record = {
            "version": 1,
            "phase": phase,
            "groups": [
                {"id": identifier, "strategy": strategy},
                {"id": "other-private-group", "strategy": "released"},
            ],
        }
        atomic_write(run / "experiment.json", record)
        directory = run / "groups" / identifier
        directory.mkdir(parents=True, exist_ok=True)
        ledger = {
            "version": 1,
            "task": data["task"],
            "objective": data["objective"],
            "baseline": data["baseline"],
            "limits": {"rounds": 2, "batch": 1},
            "attempts": [failure(1, 15), attempt(2, 48, parent="c001")],
            "rounds": [
                {"round": number, "plan": {}} for number in range(1, complete + 1)
            ],
            "audit": {"value": "PRIVATE_LEDGER_AUDIT"},
            "pending": {"request": "PRIVATE_PENDING_REQUEST"},
        }
        atomic_write(directory / "state.json", ledger)
        events = []
        for retry, parent, result in [
            (1, "c999", "transport_error"),
            (2, "original", "received"),
        ]:
            details = {"round": 2, "group": identifier, "retry": retry}
            events.extend(
                [
                    {
                        "kind": "provider_attempt",
                        "disposition": "dispatching",
                        "plan": {
                            "autonomy": {
                                "slots": [{"parent_id": parent, "mode": "anchor"}]
                            },
                            "model_instructions": "PRIVATE_MODEL_TEXT",
                        }
                        if not direct
                        else {},
                        **details,
                    },
                    {"kind": "provider_result", "disposition": result, **details},
                ]
            )
        atomic_write(
            run / "autonomy.json",
            {
                "events": [
                    *events,
                    {
                        "group": "other-private-group",
                        "kind": "provider_attempt",
                        "plan": {"marker": "PRIVATE_OTHER_GROUP"},
                    },
                ]
            },
        )
        for file in [
            run / ".holdout.seed",
            run / "audit.json",
            directory / "audit.json",
        ]:
            file.write_text("PRIVATE_NOT_JSON")
        return identifier

    def test_replay_keeps_recorded_routes_distinct_and_excludes_future_and_private_files(
        self,
    ):
        from ispopt.workflow import learning

        with TemporaryDirectory() as tmp:
            run = Path(tmp).resolve()
            identifier = self.replay_fixture(run, phase="locked")
            with patch.object(learning, "read_json", wraps=learning.read_json) as read:
                report = replay(run, identifier)
                self.assertEqual(
                    {
                        call.args[0].relative_to(run).as_posix()
                        for call in read.call_args_list
                    },
                    {
                        "experiment.json",
                        "autonomy.json",
                        f"groups/{identifier}/state.json",
                    },
                )
            first, second = report["rounds"]
            self.assertEqual(
                first["replanned"]["development_memory"]["attempts_in_context"], 0
            )
            self.assertEqual(
                second["replanned"]["development_memory"]["attempts_in_context"], 1
            )
            self.assertEqual(
                second["historical"]["provider_recommendation"]["slots"][0]["parent"],
                "original",
            )
            self.assertEqual(
                second["historical"]["provider_parent_matches_by_slot"], {1: False}
            )
            self.assertEqual(second["observed"][0]["parent"], "c001")
            self.assertEqual(
                second["observed"][0]["relative_to_parent"]["proxy_delta"], 18
            )
            self.assertNotIn("PRIVATE", str(report))
            self.assertIn(
                "Outcomes are historical development measurements.", markdown(report)
            )
            with self.assertRaisesRegex(ValueError, "select --group"):
                replay(run)
            self.replay_fixture(run, phase="search", complete=1)
            pending = replay(run, identifier)["rounds"][-1]
            self.assertEqual(pending["state"], "unobserved")
            self.assertEqual(pending["observed"], [])
            self.assertEqual(
                pending["replanned"]["development_memory"]["attempts_in_context"], 1
            )

    def test_direct_replay_uses_neutral_ledger_output(self):
        with TemporaryDirectory() as tmp:
            run = Path(tmp).resolve()
            identifier = self.replay_fixture(run, phase="audited", direct=True)
            second = replay(run, identifier)["rounds"][1]
            self.assertNotIn("development_memory", second["replanned"])
            self.assertNotIn("operator_contracts", second["replanned"])
            self.assertEqual(second["replanned"]["recommendation"]["slots"], [])
            self.assertEqual(
                second["observed"],
                [
                    {
                        "slot": 1,
                        "attempt": "c002",
                        "parent": "c001",
                        "category": "exact",
                        "cost": 48,
                    },
                ],
            )

    def test_route_evidence_keeps_history_and_replan_separate_with_no_raw_names(self):
        from ispopt.workflow import learning

        def guidance(family):
            return {
                "autonomy": {
                    "family_coverage": {
                        "basis": "earlier_completed_development_designs",
                        "families": {
                            family: {
                                "attempted": 3,
                                "falsified": 1,
                                "PRIVATE_COUNTER": 2,
                            },
                            "PRIVATE_FAMILY": {"attempted": 2},
                        },
                        "recent_stalled_families": [family, "PRIVATE_FAMILY"],
                        "recent_stalled_edit_patterns": 1,
                    },
                    "slots": [
                        {
                            "mode": "pivot",
                            "parent_id": "original",
                            "reason_codes": [
                                "stalled_structure_diversification",
                                "PRIVATE_REASON",
                            ],
                            "experiment": {
                                "direction": {
                                    "family_hint": family,
                                    "focus_component": "memory",
                                    "basis": "diversify_development_evidence",
                                    "focus_basis": "measured_resource_hotspot",
                                    "focus_node": "PRIVATE_NODE",
                                    "falsifier": {
                                        "metric": "memory_delta",
                                        "op": "ge",
                                        "threshold": 0,
                                        "PRIVATE_FIELD": "PRIVATE_VALUE",
                                    },
                                }
                            },
                        }
                    ],
                },
            }

        with TemporaryDirectory() as tmp:
            run = Path(tmp).resolve()
            group_id = self.replay_fixture(run, phase="locked")
            journal = learning.read_json(run / "autonomy.json")
            event = next(
                e
                for e in journal["events"]
                if e.get("retry") == 2 and e["kind"] == "provider_attempt"
            )
            event["plan"] = guidance("cache")
            atomic_write(run / "autonomy.json", journal)
            from ispopt.workflow.guidance import enrich_request

            def replan(request):
                result = enrich_request(request)
                result["plan"].update(guidance("fusion"))
                return result

            with patch("ispopt.workflow.guidance.enrich_request", side_effect=replan):
                report = replay(run, group_id)
            second = report["rounds"][1]
            historical = second["historical"]["provider_recommendation"]
            self.assertEqual(
                historical["family_coverage"]["families"],
                {"cache": {"attempted": 3, "falsified": 1}},
            )
            self.assertEqual(
                historical["slots"][0]["direction"]["falsifier"],
                {"metric": "memory_delta", "op": "ge", "threshold": 0},
            )
            self.assertEqual(
                second["replanned"]["recommendation"]["slots"][0]["direction"][
                    "family_hint"
                ],
                "fusion",
            )
            self.assertNotIn(
                "family_coverage", second["historical"]["engine_recommendation"]
            )
            self.assertNotIn("PRIVATE", str(report))
            self.assertIn("Recorded provider slot 1 · family `cache`", markdown(report))
            self.assertIn("Replanned slot 1 · family `fusion`", markdown(report))
            self.assertNotIn(
                "family_coverage", learning._route(guidance("cache"), direct=True)
            )
            self.assertEqual(
                learning._route(guidance("cache"), direct=True)["slots"], []
            )


if __name__ == "__main__":
    unittest.main()
