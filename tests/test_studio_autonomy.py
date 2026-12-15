"""Public Studio projections of a private autonomy journal."""

import json
import tempfile
import unittest
from pathlib import Path

from ispopt.studio.data import autonomy_view, dataset
from ispopt.studio.watch import Snapshots


_PRIVATE = "<img src=x onerror=alert(42)>/private/project/source"
_GROUP = "system-01"


def _write(target, value):
    target.parent.mkdir(parents=True, exist_ok=True)
    replacement = target.with_suffix(".new")
    replacement.write_text(json.dumps(value), encoding="utf-8")
    replacement.replace(target)


def _card():
    return {
        "version": 1,
        "mode": "single",
        "intent": "smoke",
        "selection": "exact-preferred",
        "provider": {"kind": "local", "fingerprint": _PRIVATE},
        "budget": {"rounds": 3, "batch": 1, "totalSlots": 3, "private": _PRIVATE},
        "groups": [{"id": _GROUP, "strategy": "released", "baselineCost": 30}],
        "quality": {
            "thresholds": {"mae": 0, "p99": 0, "max": 0, "custom": _PRIVATE},
            "numericRules": [
                {
                    "key": "static_reference_min_response",
                    "value": 0.5,
                    "direction": "min",
                },
                {"key": _PRIVATE, "value": 0},
            ],
        },
        "costUnit": "weighted_llvm_ir_proxy",
        "candidateScope": "adapter-native-graph",
        "iq": {"input_bits": 10, "gain_denominator": 2, "black_level": _PRIVATE},
        "assets": {"iq": "a" * 64, "quality": _PRIVATE},
        "boundaries": {
            "modelMayReceiveCandidateSource": True,
            "development": "development-evidence",
            "holdout": "never-sent",
        },
        "rules": {
            "providerAttemptsPerRound": 3,
            "restart": "resume-frozen",
            "retention": "verify-or-original",
        },
    }


def _private_journal(execution="running"):
    decision = {
        "version": 1,
        "mode": "repair_quality",
        "reason_codes": ["low_cost_narrow_gate_failure", _PRIVATE],
        "parent_id": "c001",
        "evidence": {
            "attempt_ids": ["c001", "c001", "c002", "c003", _PRIVATE, {}],
            "exact_anchor": "original",
            "lock_candidate": "c003",
        },
        "slots": [
            {
                "slot": 1,
                "mode": "repair_quality",
                "parent_id": "c001",
                "reason_codes": [_PRIVATE],
                "experiment": {
                    "focus_component": "logic",
                    "tightest_development_gates": [
                        {
                            "measure": "mae",
                            "observed": 0.1,
                            "limit": 0,
                            "direction": "max",
                        },
                        {"measure": _PRIVATE, "observed": 7, "limit": 0},
                    ],
                    "task": _PRIVATE,
                },
            }
        ],
    }
    return {
        "version": 1,
        "execution": execution,
        "reason": "provider_retries_exhausted" if execution == "blocked" else None,
        "taskCard": _card(),
        "pendingResponse": {"payload": _PRIVATE},
        "protocolHash": _PRIVATE,
        "events": [
            {"seq": 1, "kind": "prepared", "phase": "prepare"},
            {
                "seq": 2,
                "kind": "provider_attempt",
                "phase": "search",
                "group": _GROUP,
                "round": 2,
                "retry": 1,
                "plan": {"autonomy": decision, "instructions": _PRIVATE},
                "requestHash": _PRIVATE,
            },
            {
                "seq": 3,
                "kind": "provider_result",
                "phase": "search",
                "group": _GROUP,
                "round": 2,
                "disposition": "transport_error",
                "durationMs": 19,
            },
            {"seq": 4, "kind": _PRIVATE, "phase": _PRIVATE},
            {"seq": 5, "kind": "blocked", "phase": "search", "group": "system-77"},
        ],
    }


class StudioAutonomyTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.run = Path(directory.name).resolve() / "workflow"

    def write_workflow(self):
        _write(
            self.run / "experiment.json",
            {"phase": "search", "groups": [{"id": _GROUP, "strategy": "released"}]},
        )
        _write(
            self.run / "groups" / _GROUP / "state.json",
            {
                "baseline": {"evaluation": {"cost": 30}},
                "attempts": [
                    {"id": "c001", "round": 1, "slot": 1, "parent": "original"},
                    {"id": "c002", "round": 2, "slot": 1, "parent": "original"},
                    {"id": "c003", "round": 3, "slot": 1, "parent": "original"},
                ],
            },
        )

    def test_public_shape_allowlists_and_checks_prior_same_group_evidence(self):
        self.write_workflow()
        journal = _private_journal()
        _write(self.run / "autonomy.json", journal)
        project = dataset(runs=[self.run])["cases"][0]
        public = project["autonomy"]
        self.assertNotIn(_PRIVATE, json.dumps(public))
        self.assertNotIn("requestHash", json.dumps(public))
        self.assertNotIn(journal["taskCard"]["assets"]["iq"], json.dumps(public))
        self.assertEqual(public["card"]["assets"], {"iq": True, "quality": None})
        self.assertEqual(
            public["card"]["iq"], {"input_bits": 10, "gain_denominator": 2}
        )
        self.assertEqual(
            public["card"]["quality"]["numericRules"],
            [
                {
                    "key": "static_reference_min_response",
                    "value": 0.5,
                    "direction": "min",
                }
            ],
        )
        self.assertEqual([event["seq"] for event in public["events"]], [1, 2, 3, 5])
        event = public["events"][1]
        plan = event["decision"]
        self.assertEqual((plan["mode"], plan["reference"]), ("repair_quality", "c001"))
        self.assertEqual(plan["evidence"], ["c001"])
        self.assertEqual(plan["frontier"]["exact_anchor"], "original")
        self.assertIsNone(plan["frontier"]["lock_candidate"])
        self.assertEqual(plan["reasons"], ["low_cost_narrow_gate_failure"])
        self.assertEqual(
            plan["slots"][0]["gates"],
            [
                {
                    "metric": "mae",
                    "scope": None,
                    "probe": None,
                    "observed": 0.1,
                    "limit": 0,
                    "direction": "max",
                    "margin": -0.1,
                }
            ],
        )
        self.assertIsNone(public["events"][-1]["group"])
        self.assertEqual(project["groups"][0]["attempts"][1]["parent"], "original")

    def test_known_matf_probe_and_scene_failures_preserve_negative_margin(self):
        journal = _private_journal()
        experiment = journal["events"][1]["plan"]["autonomy"]["slots"][0]["experiment"]
        experiment["tightest_development_gates"] = [
            {
                "measure": measure,
                "observed": value,
                "limit": limit,
                "direction": direction,
            }
            for measure, value, limit, direction in (
                ("probe.edge_shifted.output_max_delta", 14, 12, "max"),
                ("probe.static_reference_min_response", 0.35, 0.5, "min"),
                ("reveal.vs_original_mae", 4.25, 3.25, "max"),
                ("local_motion.motion_ghost_regression", 1.3, 1, "max"),
                ("read_noise.rmse_vs_input_ratio", 0.6, 0.55, "max"),
                ("probe.secret-name.output_max_delta", 14, 12, "max"),
            )
        ]
        groups = [{"id": _GROUP, "attempts": [{"id": "c001", "round": 1}]}]
        public = autonomy_view(journal, groups)
        gates = public["events"][1]["decision"]["slots"][0]["gates"]
        self.assertEqual(
            [(gate["metric"], gate["scope"], gate["probe"]) for gate in gates],
            [
                ("output_max_delta", "probe", "edge_shifted"),
                ("static_reference_min_response", "probe", None),
                ("scene_vs_original_mae", "reveal", None),
                ("motion_ghost_regression", "local_motion", None),
                ("read_noise_rmse_vs_input_ratio", "read_noise", None),
            ],
        )
        self.assertEqual(gates[0]["margin"], -2)
        self.assertTrue(all(gate["margin"] < 0 for gate in gates))
        self.assertNotIn("secret-name", json.dumps(public))

    def test_watch_tracks_only_journal_mutations_and_legacy_remains_empty(self):
        snapshots = Snapshots(self.run)
        pending, _, _ = snapshots.collect()
        self.assertNotIn("autonomy", pending["cases"][0])
        self.write_workflow()
        legacy, _, legacy_tag = snapshots.collect()
        self.assertNotIn("autonomy", legacy["cases"][0])
        _write(self.run / "autonomy.json", _private_journal())
        running, _, running_tag = snapshots.collect()
        self.assertNotEqual(running_tag, legacy_tag)
        self.assertFalse(running["complete"])
        self.assertEqual(running["cases"][0]["autonomy"]["execution"], "running")
        _write(self.run / "autonomy.json", _private_journal("blocked"))
        blocked, _, blocked_tag = snapshots.collect()
        self.assertNotEqual(blocked_tag, running_tag)
        self.assertEqual(
            blocked["cases"][0]["autonomy"]["reason"], "provider_retries_exhausted"
        )
        self.assertTrue(blocked["complete"])
        _write(self.run / "autonomy.json", _private_journal("delivered"))
        delivered, _, _ = snapshots.collect()
        self.assertEqual(delivered["cases"][0]["autonomy"]["execution"], "delivered")
        self.assertTrue(delivered["complete"])
        _write(self.run / "autonomy.json", {"version": 100})
        unknown, _, _ = snapshots.collect()
        self.assertNotIn("autonomy", unknown["cases"][0])

    def test_unknown_states_do_not_create_autonomy(self):
        self.assertIsNone(autonomy_view({"version": 1, "execution": _PRIVATE}))
        self.assertIsNone(autonomy_view({"version": True, "execution": "ready"}))
        self.assertIsNone(autonomy_view({"version": 2, "execution": "delivered"}))
        record = _private_journal("blocked")
        record.update(reason=_PRIVATE)
        self.assertIsNone(autonomy_view(record)["reason"])

    def test_builtin_matf_explains_the_baseline_without_revealing_private_ids(self):
        self.write_workflow()
        path = self.run / "experiment.json"
        metadata = json.loads(path.read_text(encoding="utf-8"))
        metadata.update(task="matf-arch", config={"adapter": "matf-arch"})
        _write(path, metadata)
        _write(
            self.run / "groups" / _GROUP / "state.json",
            {
                "baseline": {
                    "graph": {
                        "nodes": [{"id": "private-output", "bits": 10, "inputs": []}],
                        "output": "private-output",
                    },
                    "evaluation": {"cost": 100},
                },
                "objective": {
                    "development": {
                        "scenes": ["read_noise", "local_motion"],
                        "sequences_per_scene": 3,
                    }
                },
            },
        )
        review = dataset(runs=[self.run])["cases"][0]
        self.assertEqual(review["quality"]["developmentPairs"], 12)
        self.assertEqual(review["review"]["module"], "MATF 多尺度时域降噪")
        self.assertEqual(review["review"]["outputs"][0]["id"], "n1")
        self.assertTrue(review["review"]["invariants"])
        self.assertNotIn("private-output", json.dumps(review))
        metadata["config"]["adapter"] = "trusted:private.py:create"
        _write(path, metadata)
        local = dataset(runs=[self.run])["cases"][0]
        self.assertEqual(local["review"]["module"], "本地工作流")
        self.assertFalse(local["review"]["dataflow"])
        self.assertIsNone(local["quality"]["developmentPairs"])
