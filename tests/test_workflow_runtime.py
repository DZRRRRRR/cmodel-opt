"""Test write-side gates with synthetic graphs and worker outcomes."""

from copy import deepcopy
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

from ispopt.explore.engine import fingerprint, graph_delta
from ispopt.workflow.runtime import (
    CheckedAdapter,
    EvidenceError,
    checked_measurement,
    expected_lock,
    graph_contract,
    quality_limits,
    validate_lineage,
)
from ispopt.workflow.worker import WorkerError


OBJECTIVE = {
    "graph": {"input_frames": ["current"]},
    "quality_limits": {"mae": 1, "p99": 2, "max": 3},
    "selection": "exact-preferred",
}


def measurement(
    cost=100, *, exact=True, passes=True, errors=(0, 0, 0), diagnostics=None
):
    return {
        "cost": cost,
        "exact": exact,
        "passes": passes,
        "error": dict(zip(("mae", "p99", "max"), errors)),
        **({"diagnostics": diagnostics} if diagnostics is not None else {}),
    }


def graph(body="return p[0];"):
    return {
        "output": "output",
        "nodes": [
            {
                "id": "first",
                "body": "return p[0];",
                "bits": 10,
                "inputs": [{"source": "current"}],
            },
            {"id": "output", "body": body, "bits": 10, "inputs": [{"source": "first"}]},
        ],
    }


def lineage():
    original = graph()
    exact = graph("return !(p[0]) ? 0 : p[0];")
    bounded = graph("return p[0] & 1020;")
    return {
        "limits": {"rounds": 3, "batch": 1},
        "objective": deepcopy(OBJECTIVE),
        "baseline": {
            "id": "original",
            "hash": fingerprint(original),
            "graph": original,
            "evaluation": measurement(),
        },
        "attempts": [
            {
                "id": "c001",
                "round": 1,
                "slot": 1,
                "status": "scored",
                "category": "exact",
                "parent": "original",
                "graph": exact,
                "hash": fingerprint(exact),
                "graph_delta": graph_delta(original, exact),
                "evaluation": measurement(90),
            },
            {
                "id": "c002",
                "round": 2,
                "slot": 1,
                "status": "scored",
                "category": "bounded",
                "parent": "c001",
                "graph": bounded,
                "hash": fingerprint(bounded),
                "graph_delta": graph_delta(exact, bounded),
                "evaluation": measurement(60, exact=False, errors=(0.4, 1, 2)),
            },
            {
                "id": "c003",
                "round": 3,
                "slot": 1,
                "status": "duplicate",
                "category": "duplicate",
                "parent": "c002",
                "duplicate_of": "c001",
                "graph": exact,
                "hash": fingerprint(exact),
                "graph_delta": graph_delta(bounded, exact),
            },
        ],
        "locked": None,
    }


def checked_worker(*, mode="sandbox"):
    worker = SimpleNamespace(
        name="fixture",
        objective=deepcopy(OBJECTIVE),
        baseline=Mock(return_value=(graph(), measurement())),
        audit=Mock(return_value=(measurement(), 12)),
        evaluate=Mock(return_value=measurement()),
        normalize=Mock(return_value=graph()),
        failure_guidance=Mock(return_value={"code": "fixture"}),
    )
    return CheckedAdapter(worker, {"mode": mode}), worker


class RuntimeTests(unittest.TestCase):
    def test_quality_aliases_and_contradictory_measurements_fail_closed(self):
        alias = {
            "quality_rules": {"all_vs_original_mae": 0.5},
            "quality_limits": {"p99": 1},
        }
        self.assertEqual(quality_limits(alias), {"mae": 0.5, "p99": 1})
        with self.assertRaisesRegex(EvidenceError, "ambiguous"):
            quality_limits({**alias, "quality_limits": {"mae": 1}})
        for data, guidance in [
            (measurement(errors=(0.25, 0, 0)), "sample-exact"),
            (measurement(exact=False, errors=(0, 0, 4)), "quality threshold"),
            (measurement(cost=2**53), "portable numeric range"),
            (
                measurement(diagnostics={"resource_components": {"logic": -1}}),
                "resource components",
            ),
            (
                measurement(
                    diagnostics={"quality_margins": [{"measure": "mae", "margin": -1}]}
                ),
                "negative margin",
            ),
            (
                measurement(diagnostics={"quality_failures": [{"measure": "mae"}]}),
                "quality failure",
            ),
        ]:
            with (
                self.subTest(guidance=guidance),
                self.assertRaisesRegex(EvidenceError, guidance),
            ):
                checked_measurement(data, OBJECTIVE)
        result = measurement(passes=False, exact=False, errors=(0, 0, 4))
        self.assertEqual(checked_measurement(result, OBJECTIVE), result)

    def test_required_probe_values_are_checked_against_frozen_min_and_max(self):
        objective = {
            **OBJECTIVE,
            "external_probe_limits": {
                "motion_min_response": 2,
                "output_max_delta": 5,
            },
        }
        ok = measurement(
            diagnostics={
                "fixed_probes": {
                    "interventions": {"motion_min_response": 2},
                    "image_probe_summary": {
                        "boundary": {"max": 5},
                        "impulse": {"max": 4},
                    },
                }
            }
        )
        self.assertEqual(checked_measurement(ok, objective), ok)
        with self.assertRaisesRegex(EvidenceError, "probe result missing"):
            checked_measurement(measurement(), objective)
        for key, value in [("motion_min_response", 1), ("output_max_delta", 6)]:
            candidate = deepcopy(ok)
            fixed = candidate["diagnostics"]["fixed_probes"]
            if key == "motion_min_response":
                fixed["interventions"][key] = value
            else:
                fixed["image_probe_summary"]["boundary"]["max"] = value
            with (
                self.subTest(key=key),
                self.assertRaisesRegex(EvidenceError, "probe result conflicts"),
            ):
                checked_measurement(candidate, objective)

    def test_image_delta_rejects_intervention_substitution_and_malformed_probes(self):
        objective = {**OBJECTIVE, "external_probe_limits": {"output_max_delta": 5}}
        for probes in (
            {"interventions": {"output_max_delta": 0}},
            {
                "interventions": {"output_max_delta": 0},
                "image_probe_summary": {"boundary": {"max": 12}},
            },
        ):
            with (
                self.subTest(probes=probes),
                self.assertRaisesRegex(EvidenceError, "intervention"),
            ):
                checked_measurement(
                    measurement(diagnostics={"fixed_probes": probes}), objective
                )
        for probes in (
            [],
            {"interventions": []},
            {"interventions": {"motion_min_response": "4"}},
            {"interventions": {"motion_min_response": True}},
            {"image_probe_summary": []},
            {"image_probe_summary": {"boundary": 4}},
            {"image_probe_summary": {"boundary": {"max": None}}},
            {"image_probe_summary": {"boundary": {"max": "4"}}},
        ):
            with (
                self.subTest(probes=probes),
                self.assertRaisesRegex(EvidenceError, "probe"),
            ):
                checked_measurement(
                    measurement(diagnostics={"fixed_probes": probes}), OBJECTIVE
                )

    def test_negative_pixel_count_is_a_measurement_error_even_after_quality_failure(
        self,
    ):
        count = "coarse_intervention_min_changed_pixels"
        adapter, worker = checked_worker()
        worker.objective["external_probe_limits"] = {count: 0}
        result = measurement(
            passes=False,
            exact=False,
            errors=(1, 2, 3),
            diagnostics={"fixed_probes": {"interventions": {count: -1}}},
        )
        worker.evaluate.return_value = result
        with self.assertRaisesRegex(EvidenceError, "negative magnitude or count probe"):
            adapter.evaluate(graph())
        worker.evaluate.assert_called_once()
        self.assertEqual(adapter.activity[-1]["outcome"], "invalid_measurement")

        with self.assertRaisesRegex(EvidenceError, "negative magnitude or count probe"):
            checked_measurement(result, OBJECTIVE)
        result["diagnostics"]["fixed_probes"]["interventions"][count] = 2
        with self.assertRaisesRegex(EvidenceError, "nonnegative lower limit"):
            checked_measurement(
                result, {**OBJECTIVE, "external_probe_limits": {count: -1}}
            )

    def test_signed_response_measurements_preserve_direction_and_gate_outcome(self):
        lower, upper = "custom_min_response", "flash_max_response"
        objective = {**OBJECTIVE, "external_probe_limits": {lower: -4, upper: -0.5}}
        observations = {lower: -3, upper: -1.5}
        data = measurement(
            diagnostics={"fixed_probes": {"interventions": observations}}
        )
        self.assertEqual(checked_measurement(data, objective), data)
        for label, violates in ((lower, -5), (upper, -0.25)):
            failed = deepcopy(data)
            failed["diagnostics"]["fixed_probes"]["interventions"][label] = violates
            with (
                self.subTest(label=label),
                self.assertRaisesRegex(
                    EvidenceError, "probe result conflicts with frozen limit"
                ),
            ):
                checked_measurement(failed, objective)
            failed["passes"] = False
            self.assertEqual(checked_measurement(failed, objective), failed)

    def test_graph_shape_and_ports_reject_forward_unknown_or_duplicate_dependencies(
        self,
    ):
        base = graph()
        self.assertEqual(graph_contract(base, OBJECTIVE), base)
        mixed = graph()
        mixed["nodes"][0]["inputs"] = ["current", {"coord": "pixels", "level": 0}]
        mixed["nodes"][1]["inputs"] = [
            "first",
            {"coord": "phase_x"},
            {"coord": "phase_y"},
        ]
        self.assertEqual(graph_contract(mixed, OBJECTIVE), mixed)
        for field, value, node, pattern in [
            ("inputs", [{"source": "output"}], 0, "preceding"),
            ("inputs", [{"source": "missing"}], 0, "preceding"),
            ("inputs", ["missing"], 0, "preceding"),
            ("inputs", ["output"], 0, "preceding"),
            ("inputs", [3], 0, "port representation"),
            ("inputs", [{"coord": "wall_time"}], 0, "port representation"),
            ("id", "first", 1, "identity"),
            ("bits", True, 0, "width"),
            ("inputs", {"source": "first"}, 1, "ports"),
        ]:
            candidate = graph()
            candidate["nodes"][node][field] = value
            with (
                self.subTest(field=field, value=value),
                self.assertRaisesRegex(EvidenceError, pattern),
            ):
                graph_contract(candidate, OBJECTIVE)
        with self.assertRaisesRegex(EvidenceError, "output"):
            graph_contract({**base, "output": "unknown"}, OBJECTIVE)

    def test_lineage_rejects_hash_parent_delta_duplicate_and_lock_tampering(self):
        original = lineage()
        original["locked"] = expected_lock(original)
        validate_lineage(original)
        self.assertEqual(original["locked"]["id"], "c001")
        for index, field, value, error in [
            (0, "hash", "bad hash", "graph identity"),
            (0, "graph", graph("return 0;"), "graph identity"),
            (0, "parent", "c002", "earlier available"),
            (1, "graph_delta", {}, "parent delta"),
            (2, "duplicate_of", "original", "duplicate identity"),
            (1, "category", "exact", "score category"),
            (2, "slot", 2, "slot sequence"),
        ]:
            state = deepcopy(original)
            state["attempts"][index][field] = value
            with (
                self.subTest(field=field),
                self.assertRaisesRegex(EvidenceError, error),
            ):
                validate_lineage(state)
        state = deepcopy(original)
        state["locked"]["hash"] = state["attempts"][1]["hash"]
        with self.assertRaisesRegex(EvidenceError, "frozen selection"):
            validate_lineage(state)
        state["locked"] = None
        state["objective"]["selection"] = "cheapest"
        self.assertEqual(expected_lock(state)["id"], "c002")
        state["attempts"].clear()
        self.assertEqual(expected_lock(state)["id"], "original")

    def test_sandbox_baseline_must_reproduce_graph_and_numeric_evidence(self):
        adapter, worker = checked_worker()
        worker.baseline.side_effect = [
            (graph(), measurement(diagnostics={"timing": 1})),
            (graph(), measurement(diagnostics={"timing": 3})),
        ]
        adapter.baseline()
        self.assertEqual(worker.baseline.call_count, 2)
        worker.baseline.side_effect = [
            (graph(), measurement()),
            (graph(), measurement(90)),
        ]
        with self.assertRaisesRegex(EvidenceError, "reproduction mismatch"):
            adapter.baseline()
        process, worker = checked_worker(mode="process")
        process.baseline()
        worker.baseline.assert_called_once()

    def test_sandbox_rejects_individually_passing_baselines_with_different_regressions_or_probes(
        self,
    ):
        case = "a" * 64
        _, worker = checked_worker()
        worker.objective.update(
            external_probe_limits={"motion_min_response": 2, "output_max_delta": 5},
            assurance={
                "version": 1,
                "developmentSamples": 4,
                "holdoutSamples": 8,
                "sampleUnit": "samples",
                "requireDesign": False,
                "regressions": [{"caseHash": case, "metric": "max", "limit": 2}],
                "maxRelativeCostUncertainty": 0.5,
            },
        )
        adapter = CheckedAdapter(worker, {"mode": "sandbox"})
        diagnostics = {
            "development_sample_count": 4,
            "regressions": {case: 0},
            "cost_uncertainty": {"method": "sensitivity", "relative": 0.1},
            "fixed_probes": {
                "interventions": {"motion_min_response": 3},
                "image_probe_summary": {"boundary": {"max": 4}},
            },
        }
        variants = [
            {"regressions": {case: 1}},
            {"cost_uncertainty": {"method": "sensitivity", "relative": 0.2}},
            {
                "fixed_probes": {
                    "interventions": {"motion_min_response": 4},
                    "image_probe_summary": {"boundary": {"max": 4}},
                }
            },
            {
                "fixed_probes": {
                    "interventions": {"motion_min_response": 3},
                    "image_probe_summary": {"boundary": {"max": 5}},
                }
            },
        ]
        for changes in variants:
            worker.baseline.reset_mock()
            worker.baseline.side_effect = [
                (graph(), measurement(diagnostics=deepcopy(diagnostics))),
                (
                    graph(),
                    measurement(diagnostics={**deepcopy(diagnostics), **changes}),
                ),
            ]
            with (
                self.subTest(changes=changes),
                self.assertRaisesRegex(EvidenceError, "reproduction mismatch"),
            ):
                adapter.baseline()
            self.assertEqual(worker.baseline.call_count, 2)

    def test_only_retryable_development_infrastructure_fault_retries(self):
        adapter, worker = checked_worker()
        worker.evaluate.side_effect = [WorkerError("worker_timeout"), measurement()]
        self.assertEqual(adapter.evaluate(graph()), measurement())
        self.assertEqual(
            [step["outcome"] for step in adapter.activity], ["infra_error", "completed"]
        )
        self.assertTrue(
            all(step["elapsedMs"] >= 0 and step["endedAt"] for step in adapter.activity)
        )
        self.assertIsNone(adapter.failure_guidance(None, graph(), {}))
        worker.normalize.side_effect = WorkerError(
            "adapter_error", "PRIVATE_DIAGNOSTIC"
        )
        with self.assertRaises(WorkerError):
            adapter.normalize(graph())
        worker.normalize.assert_called_once()
        self.assertEqual(
            adapter.failure_guidance(None, graph(), {}), {"code": "fixture"}
        )
        worker.evaluate.reset_mock()
        worker.evaluate.side_effect = [
            measurement(exact=True, errors=(1, 1, 1)),
            measurement(),
        ]
        with self.assertRaisesRegex(EvidenceError, "sample-exact"):
            adapter.evaluate(graph())
        worker.evaluate.assert_called_once()

    def test_independent_audit_never_retries_even_on_retryable_worker_error(self):
        adapter, worker = checked_worker()
        worker.audit.side_effect = [WorkerError("worker_timeout"), (measurement(), 12)]
        with self.assertRaises(WorkerError):
            adapter.audit(graph(), "PRIVATE_FIXTURE_SEED")
        worker.audit.assert_called_once()
        worker.audit.reset_mock()
        worker.audit.side_effect = None
        worker.audit.return_value = (measurement(), True)
        with self.assertRaisesRegex(EvidenceError, "positive sample count"):
            adapter.audit(graph(), "PRIVATE_FIXTURE_SEED")
        worker.audit.assert_called_once()


if __name__ == "__main__":
    unittest.main()
