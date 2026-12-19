"""Research strategy contract tests using synthesized ledger observations."""

from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from ispopt.explore.engine import Engine, fingerprint, graph_delta
from ispopt.workflow.autonomous import GuidedProvider
from ispopt.workflow.experiment import DirectEngine, Experiment, ResearchEngine
from ispopt.workflow.guidance import enrich_request
from ispopt.workflow.model_context import model_state
from ispopt.workflow.project import Project
from ispopt.workflow.research import plan as research_plan
from ispopt.workflow.runtime import ManagedExperiment


MEASURES = ("motion_min_response", "static_min_response")
BODY = """
int value = p[0] + p[1];
int threshold = value + t * 3;
int residual = (value - 2 * t) / 3;
return threshold + residual;
"""
RESEARCH_FIXTURE = Path(__file__).resolve().parents[1] / "examples/workflow/research"


def graphs():
    filtered = {
        "id": "stencil",
        "bits": 10,
        "body": "return (p[0]+p[1]+p[2]+p[3]+2)/4;",
        "inputs": [
            {"source": "current", "dy": dy, "dx": dx} for dy in (0, 1) for dx in (0, 1)
        ],
    }
    references = [{"source": "stencil"}, {"source": "reference"}]
    baseline = {
        "version": 1,
        "output": "out",
        "nodes": [
            filtered,
            {"id": "estimator", "t": 14, "inputs": references, "body": BODY},
            {
                "id": "out",
                "t": 0,
                "inputs": [{"source": "estimator"}],
                "body": "return p[0];",
            },
        ],
    }
    optimized = deepcopy(baseline)
    optimized["nodes"][0]["storage"] = "line"
    fused = {
        "version": 1,
        "output": "out",
        "nodes": [
            deepcopy(filtered),
            {"id": "out", "t": 0, "inputs": references, "body": BODY},
        ],
    }
    return baseline, optimized, fused


def reading(cost, values=(4, 6), *, passes=True, exact=True):
    return {
        "passes": passes,
        "exact": exact,
        "cost": cost,
        "error": {
            "mae": 0 if exact else 2,
            "max": 0 if exact else 9,
            "p99": 0 if exact else 5,
        },
        "diagnostics": {
            "fixed_probes": {
                "interventions": {
                    **{
                        key: value
                        for key, value in zip(MEASURES, values)
                        if value is not None
                    },
                    "private_min_response": 0,
                }
            },
            "quality_failures": [
                {
                    "measure": "probe." + key,
                    "scope": "probe",
                    "direction": "min",
                    "limit": 1,
                    "observed": value,
                }
                for key, value in zip(MEASURES, values)
                if value is not None and value < 1
            ],
            "worker_trace": "PRIVATE_WORKER_TRACE",
        },
    }


def row(identifier, round_number, parent, before, after, measurement, category):
    return {
        "id": identifier,
        "round": round_number,
        "slot": 1,
        "parent": parent,
        "status": "scored",
        "category": category,
        "graph": after,
        "hash": fingerprint(after),
        "graph_delta": graph_delta(before, after),
        "evaluation": measurement,
        "private_metadata": "PRIVATE_ATTEMPT_METADATA",
    }


def ledger(*, completed=1, slots=2, selection="exact-preferred"):
    baseline, optimized, fused = graphs()
    return {
        "task": "research-fixture",
        "objective": {
            "selection": selection,
            "graph": {
                "input_frames": ["current", "reference"],
                "input_ranges": {"current": [0, 1023], "reference": [0, 1023]},
            },
            "external_probe_limits": {key: 1 for key in MEASURES},
            "development": {"seed": "PRIVATE_DEV_SEED"},
        },
        "baseline": {
            "id": "original",
            "status": "baseline",
            "category": "exact",
            "graph": baseline,
            "hash": fingerprint(baseline),
            "evaluation": reading(100),
        },
        "attempts": [
            row("c001", 1, "original", baseline, optimized, reading(80), "exact"),
            row(
                "c002",
                1,
                "original",
                baseline,
                fused,
                reading(20, (0, 0), passes=False, exact=False),
                "quality_failed",
            ),
        ],
        "rounds": [None] * completed,
        "limits": {"rounds": 3, "batch": slots},
        "holdout_commitment": "PRIVATE_HOLDOUT",
        "audit": {"note": "PRIVATE_AUDIT"},
    }


def request(state, strategy="research"):
    experiment = ManagedExperiment(Path("."), None)
    engine = experiment._engine(
        {"id": "test-group", "strategy": strategy}, SimpleNamespace(controls=None)
    )
    return engine._request(state)


def slots(value):
    return value["plan"]["autonomy"]["slots"]


def trace_state():
    state = ledger(completed=0)
    state["objective"]["quality_limits"] = {"max": 3}
    names = ["signal_a", "signal_b", "original_output"]
    state["objective"]["information_columns"] = names.copy()
    diagnostics = state["baseline"]["evaluation"]["diagnostics"]
    diagnostics["information_trace"] = {
        "version": 1,
        "columns": names.copy(),
        "rows": [
            [410253, -47223, -33562],
            [410253, -47228, -33557],
            [410257, -47223, -33557],
            [410257, -47228, -33562],
        ],
    }
    diagnostics["information_study"] = {
        "status": "observed",
        "private": "FORGED_AGGREGATE",
    }
    return state


def manual(group, state, case=None):
    engine = Experiment(Path("."))._engine({"id": "fixture", "strategy": group}, None)
    if case is not None:
        case.assertIsInstance(
            engine, ResearchEngine if group == "research" else DirectEngine
        )
    return engine._request(state)


def control(value):
    return value["plan"]["research"]["controlled_test"]


class ResearchStrategyTests(unittest.TestCase):
    def test_initial_slots_preserve_anchor_and_innovate_with_source_observations(self):
        initial = ledger(completed=0)
        enhanced = enrich_request(request(initial))
        self.assertEqual(
            [slot["mode"] for slot in slots(enhanced)], ["anchor", "innovate"]
        )
        research = enhanced["plan"]["research"]
        self.assertEqual(research["scope"], "prior_completed_development")
        self.assertEqual(
            research["source_math"]["items"][0]["kind"], "separable_kernel"
        )
        self.assertEqual(research["declared_stream_joins"][0]["node"], "estimator")
        self.assertEqual(
            research["declared_stream_joins"][0]["streams"], ["current", "reference"]
        )
        anchor, innovation = (
            slot["experiment"]["research_question"] for slot in slots(enhanced)
        )
        self.assertEqual(
            (anchor["kind"], anchor["node"]), ("integer_identity", "stencil")
        )
        self.assertEqual(innovation["kind"], "sufficient_information")
        self.assertEqual(innovation["declared_join"]["node"], "estimator")
        self.assertIsNone(control(enhanced))
        self.assertEqual(enhanced["context"]["history"], [])
        self.assertEqual(enhanced["context"]["parents"], [])

    def test_innovate_uses_sample_supported_compact_branch_state(self):
        state = ledger(completed=0)
        fixture = {
            name: json.loads((RESEARCH_FIXTURE / f"{name}.json").read_text())
            for name in ("graph", "objective", "trace")
        }
        state["attempts"] = []
        state["baseline"]["graph"] = fixture["graph"]
        state["baseline"]["hash"] = fingerprint(fixture["graph"])
        state["objective"].update(fixture["objective"])
        diagnostics = state["baseline"]["evaluation"]["diagnostics"]
        diagnostics["information_trace"] = fixture["trace"]

        for source in (request(state), manual("research", state)):
            enhanced = enrich_request(source)
            anchor, innovation = slots(enhanced)
            self.assertEqual(
                (anchor["mode"], innovation["mode"]), ("anchor", "innovate")
            )
            question = innovation["experiment"]["research_question"]
            self.assertEqual(question["basis_id"], "original")
            self.assertEqual(question["kind"], "compress_branch_state")
            self.assertEqual(question["track"], "exact")
            self.assertEqual(question["interface_index"], 0)
            self.assertEqual(question["encoded_signals"], ["guide_delta"])
            self.assertEqual(question["retained_signals"], ["current"])
            self.assertEqual(question["state_bounds"], [2, 2])
            self.assertEqual(question["interval_state_minimum"], 3)
            study = enhanced["plan"]["research"]["information_study"]
            interface = study["state_interfaces"]["exact"][question["interface_index"]]
            self.assertEqual(interface["encoded"], [1])
            self.assertEqual(interface["retained"], [0])
            encoded = json.dumps(enhanced)
            for row in fixture["trace"]["rows"]:
                self.assertNotIn(json.dumps(row), encoded)
            self.assertNotIn("information_trace", encoded)

    def test_singleton_signal_buckets_do_not_trigger_state_encoding(self):
        state = trace_state()
        diagnostics = state["baseline"]["evaluation"]["diagnostics"]
        diagnostics["information_trace"]["rows"] = [
            [i, 100 + i, i * 10] for i in range(6)
        ]
        enhanced = enrich_request(request(state))
        study = enhanced["plan"]["research"]["information_study"]
        self.assertEqual(study["coverage"]["one_to_one_columns"], [0, 1])
        self.assertEqual(study["state_interfaces"], {"exact": [], "bounded": []})
        question = slots(enhanced)[1]["experiment"]["research_question"]
        self.assertEqual(question["kind"], "test_signal_subset")

    def test_single_control_on_actual_failed_parent_keeps_exact_anchor(self):
        value = enrich_request(request(ledger(slots=4)))
        repairs = [
            slot
            for slot in slots(value)
            if "parameter_binding_test" in slot["reason_codes"]
        ]
        self.assertEqual(len(repairs), 1)
        self.assertEqual(
            (repairs[0]["mode"], repairs[0]["parent_id"]), ("repair_quality", "c002")
        )
        self.assertIn("joint_response_loss", repairs[0]["reason_codes"])
        self.assertEqual(
            (slots(value)[0]["mode"], slots(value)[0]["parent_id"]), ("anchor", "c001")
        )
        test = control(value)
        self.assertEqual(
            (test["parent_id"], test["reference_id"]), ("c002", "original")
        )
        self.assertEqual(
            {
                key: test["binding"][key]
                for key in (
                    "source_node",
                    "target_node",
                    "field",
                    "reference_value",
                    "candidate_value",
                )
            },
            {
                "source_node": "estimator",
                "target_node": "out",
                "field": "t",
                "reference_value": 14,
                "candidate_value": 0,
            },
        )
        self.assertEqual(
            [item["measure"] for item in test["response_losses"]], list(MEASURES)
        )

    def test_cheapest_final_batch_keeps_feasible_parent_alongside_the_test(self):
        value = enrich_request(request(ledger(completed=2, selection="cheapest")))
        self.assertEqual(
            [(item["mode"], item["parent_id"]) for item in slots(value)],
            [
                ("converge", "c001"),
                ("repair_quality", "c002"),
            ],
        )

    def test_single_slot_does_not_displace_exact_route_for_parameter_test(self):
        value = enrich_request(request(ledger(slots=1)))
        (slot,) = slots(value)
        self.assertNotIn("parameter_binding_test", slot["reason_codes"])
        self.assertNotEqual(slot["parent_id"], "c002")

    def test_no_specific_question_without_joint_response_and_unique_moved_binding(self):
        for values, target_t in (
            ((0, None), 0),
            ((0, 3), 0),
            ((0, 0), 14),
            ((0, 0), None),
        ):
            with self.subTest(values=values, target_t=target_t):
                state = ledger()
                failed = state["attempts"][1]
                failed["evaluation"] = reading(20, values, passes=False, exact=False)
                if target_t is None:
                    del failed["graph"]["nodes"][-1]["t"]
                else:
                    failed["graph"]["nodes"][-1]["t"] = target_t
                value = enrich_request(request(state))
                self.assertIsNone(control(value))
                self.assertTrue(
                    all(
                        "parameter_binding_test" not in s["reason_codes"]
                        for s in slots(value)
                    )
                )

    def test_uses_the_failed_programs_actual_parent_binding(self):
        state = ledger(completed=2)
        intermediate, failed = state["attempts"]
        intermediate["graph"]["nodes"][1]["t"] = 19
        intermediate["hash"] = fingerprint(intermediate["graph"])
        failed.update(parent=intermediate["id"], round=2)
        failed["graph_delta"] = graph_delta(intermediate["graph"], failed["graph"])
        value = enrich_request(request(state))
        test = control(value)
        self.assertEqual(test["reference_id"], "c001")
        self.assertEqual(test["binding"]["reference_value"], 19)
        self.assertIn("alternative", test)

        context = value["context"]
        # The planner must not infer the failed program's reference value from
        # the available original if the real parent graph is missing.
        context["parents"] = [p for p in context["parents"] if p["id"] != "c001"]
        self.assertIsNone(research_plan(context)["research"]["controlled_test"])

    def test_previous_controls_distinguish_isolated_compound_missing_and_failures(self):
        for outcome, values, changed_body, expected in (
            (
                "passing",
                (4, 6),
                False,
                ("binding_only", "responses_restored_on_development"),
            ),
            ("compound", (4, 6), True, ("not_binding_only", "inconclusive")),
            ("missing", (4, None), False, ("binding_only", "inconclusive")),
            ("refuted", (4, 0), False, ("binding_only", "prediction_failed")),
        ):
            with self.subTest(outcome=outcome):
                state = ledger(completed=2)
                failed = state["attempts"][1]
                changed = deepcopy(failed["graph"])
                changed["nodes"][-1]["t"] = 14
                if changed_body:
                    changed["nodes"][-1]["body"] += " /* also touched body */"
                state["attempts"].append(
                    row(
                        "c003",
                        2,
                        failed["id"],
                        failed["graph"],
                        changed,
                        reading(40, values, passes=outcome in ("passing", "compound")),
                        "exact"
                        if outcome in ("passing", "compound")
                        else "quality_failed",
                    )
                )
                value = enrich_request(request(state))
                (check,) = value["plan"]["research"]["previous_controls"]
                self.assertEqual(
                    (check["parent_id"], check["child_id"]), ("c002", "c003")
                )
                self.assertEqual((check["control"], check["verdict"]), expected)
                self.assertEqual(check["responses"][1]["reading"], values[1])
                self.assertIsNone(control(value))

    def test_binding_only_control_avoids_repeating_same_question_on_sibling(self):
        state = ledger(completed=2)
        failed = state["attempts"][1]
        sibling = deepcopy(failed["graph"])
        sibling["nodes"][0]["storage"] = "line"
        restored = deepcopy(failed["graph"])
        restored["nodes"][-1]["t"] = 14
        state["attempts"].extend(
            (
                row(
                    "c003",
                    2,
                    "original",
                    state["baseline"]["graph"],
                    sibling,
                    reading(18, (0, 0), passes=False, exact=False),
                    "quality_failed",
                ),
                row("c004", 2, "c002", failed["graph"], restored, reading(45), "exact"),
            )
        )
        value = enrich_request(request(state))
        self.assertIsNone(control(value))
        self.assertTrue(
            all("parameter_binding_test" not in s["reason_codes"] for s in slots(value))
        )
        (check,) = value["plan"]["research"]["previous_controls"]
        self.assertEqual((check["parent_id"], check["child_id"]), ("c002", "c004"))
        self.assertEqual(check["control"], "binding_only")

    def test_model_projection_excludes_future_group_and_private_evidence(self):
        state = ledger()
        failed = state["attempts"][1]
        future = deepcopy(failed)
        future.update(id="c099", round=2, hypothesis="UNFINISHED_FUTURE_HYPOTHESIS")
        state["attempts"].append(future)
        value = enrich_request(request(state))
        self.assertEqual(
            [r["id"] for r in value["context"]["history"]], ["c001", "c002"]
        )
        text = json.dumps(value)
        for marker in (
            "c099",
            "UNFINISHED_FUTURE",
            "PRIVATE_WORKER_TRACE",
            "PRIVATE_ATTEMPT_METADATA",
            "PRIVATE_DEV_SEED",
            "PRIVATE_HOLDOUT",
            "PRIVATE_AUDIT",
            "private_min_response",
        ):
            self.assertNotIn(marker, text)
        other_group = ledger()
        other_group["attempts"][1]["evaluation"] = reading(
            20, (4, 6), passes=False, exact=False
        )
        other = enrich_request(request(other_group))
        self.assertIsNone(control(other))
        self.assertIsNotNone(control(value))

    def test_engine_rejects_selector_references_outside_completed_group(self):
        class UnavailableSelector:
            def select_graphs(self, context):
                return ["c999"]

        projected = model_state(ledger())
        with self.assertRaisesRegex(ValueError, "unavailable development graph"):
            Engine(Path("."), None, UnavailableSelector())._request(projected)

    def test_released_and_direct_keep_existing_surfaces(self):
        state = ledger()
        released = enrich_request(request(state, "released"))
        self.assertNotIn("research", released["plan"])
        self.assertFalse(
            any(
                "parameter_binding_test" in slot["reason_codes"]
                for slot in slots(released)
            )
        )
        direct = request(state, "direct")
        self.assertEqual(direct["plan"], {})
        self.assertNotIn("fixed_probes", json.dumps(direct))

    def test_graphless_errors_do_not_block_research_with_open_parent_slots(self):
        state = ledger()
        state["attempts"].append(
            {
                "id": "c003",
                "round": 1,
                "slot": 2,
                "parent": "original",
                "status": "error",
                "category": "error",
            }
        )
        for name, run in (
            ("managed", lambda: request(state)),
            ("manual", lambda: manual("research", state)),
        ):
            with self.subTest(run=name):
                value = run()
                context = value["context"]
                self.assertEqual(
                    {row["id"] for row in context["parents"]}, {"c001", "c002"}
                )
                self.assertEqual(
                    {row["id"] for row in context["history"]}, {"c001", "c002", "c003"}
                )

    def test_managed_autonomy_dispatch_delivers_research_only_to_system_group(self):
        class Journal:
            def __init__(self):
                self.state = {"events": [], "provider": {"kind": "fixture"}}

            def event(self, kind, phase, **fields):
                self.state["events"].append({"kind": kind, "phase": phase, **fields})

        seen = []
        provider = SimpleNamespace(
            propose=lambda value: seen.append(value) or {"candidates": []}
        )
        with patch(
            "ispopt.workflow.autonomous._provider",
            return_value=(provider, {"kind": "fixture"}),
        ):
            with patch("ispopt.workflow.autonomous._check_runtime"):
                for strategy, is_direct in (
                    ("direct", True),
                    ("released", False),
                    ("research", False),
                ):
                    group = GuidedProvider(provider, Journal(), strategy, is_direct)
                    group.propose(request(trace_state(), strategy))
        direct, released, research = seen
        self.assertEqual(direct["plan"], {})
        self.assertTrue(slots(released))
        for value in (direct, released):
            encoded = json.dumps(value)
            for forbidden in ("information_study", "state_interfaces", "signal_a"):
                self.assertNotIn(forbidden, encoded)
        study = research["plan"]["research"]["information_study"]
        self.assertEqual(study["status"], "observed")
        self.assertEqual(study["columns"], ["signal_a", "signal_b"])
        for value in seen:
            encoded = json.dumps(value)
            for forbidden in ("information_trace", "FORGED_AGGREGATE", "410253"):
                self.assertNotIn(forbidden, encoded)

    def test_information_trace_is_aggregated_for_managed_and_manual_research_only(self):
        state = trace_state()
        for run in (request, manual):
            for strategy in ("research", "released", "direct"):
                with self.subTest(run=run.__name__, strategy=strategy):
                    value = (
                        run(strategy, state) if run is manual else run(state, strategy)
                    )
                    encoded = json.dumps(value, sort_keys=True)
                    for forbidden in (
                        "information_trace",
                        "FORGED_AGGREGATE",
                        "information_columns",
                        "410253",
                        "-47223",
                        "-33562",
                        "original_output",
                    ):
                        self.assertNotIn(forbidden, encoded)
                    if strategy != "research":
                        self.assertNotIn("information_study", encoded)
                        self.assertNotIn("signal_a", encoded)
                        continue
                    self.assertNotIn("information_study", json.dumps(value["context"]))
                    research = value["plan"]["research"]
                    study = research["information_study"]
                    self.assertEqual(study["columns"], ["signal_a", "signal_b"])
                    self.assertEqual(study["exact"]["minimal"][0]["columns"], [0, 1])
                    self.assertEqual(study["bounded"]["minimal"][0]["columns"], [])
                    self.assertEqual(study["bounded"]["max_error"], 3)
                    self.assertEqual(study["exact"]["conflict"]["output_gap"], 5)
                    self.assertEqual(
                        slots(enrich_request(value))[1]["experiment"][
                            "research_question"
                        ]["kind"],
                        "test_signal_subset",
                    )
        manual("research", state, self)
        manual("direct", state, self)

    def test_information_trace_rejects_undeclared_bad_shape_dtype_and_aggregate(self):
        for variant in (
            "undeclared",
            "wrong_names",
            "wrong_count",
            "bool",
            "float",
            "aggregate",
            "bool_version",
            "failed_baseline",
            "approximate_baseline",
            "attempt_only",
        ):
            with self.subTest(variant=variant):
                state = trace_state()
                diagnostics = state["baseline"]["evaluation"]["diagnostics"]
                raw = diagnostics["information_trace"]
                if variant == "undeclared":
                    state["objective"].pop("information_columns")
                elif variant == "wrong_names":
                    raw["columns"][0] = "UNAPPROVED_COLUMN"
                elif variant == "wrong_count":
                    raw["rows"] = [line[:-1] for line in raw["rows"]]
                elif variant == "bool":
                    raw["rows"][0][0] = True
                elif variant == "float":
                    raw["rows"][0][0] = 1.2
                elif variant == "aggregate":
                    diagnostics.pop("information_trace")
                elif variant == "bool_version":
                    raw["version"] = True
                elif variant == "failed_baseline":
                    state["baseline"]["evaluation"]["passes"] = False
                elif variant == "approximate_baseline":
                    state["baseline"]["evaluation"]["exact"] = False
                elif variant == "attempt_only":
                    state["attempts"][0]["evaluation"]["diagnostics"][
                        "information_trace"
                    ] = diagnostics.pop("information_trace")
                    state["rounds"] = [None]
                for value in (request(state), manual("research", state)):
                    encoded = json.dumps(value)
                    self.assertNotIn("FORGED_AGGREGATE", encoded)
                    self.assertNotIn("UNAPPROVED_COLUMN", encoded)
                    self.assertNotIn("information_trace", encoded)
                    study = value["plan"]["research"].get("information_study")
                    if variant in ("undeclared", "aggregate", "attempt_only"):
                        self.assertIsNone(study)
                    else:
                        self.assertEqual(study["status"], "unavailable")
                        self.assertNotIn("columns", study)
                        self.assertNotIn("state_interfaces", study)

    def test_information_payload_keys_cannot_leak_through_research_source_metadata(
        self,
    ):
        state = trace_state()
        state["objective"]["graph"]["information_trace"] = ["RAW_OBJECTIVE_TRACE"]
        state["baseline"]["graph"]["nodes"][0]["informationStudy"] = (
            "FORGED_SOURCE_AGGREGATE"
        )
        saved = deepcopy(state)
        for value in (request(state), manual("research", state)):
            self.assertNotIn("information_study", json.dumps(value["context"]))
            self.assertNotIn("RAW_OBJECTIVE_TRACE", json.dumps(value))
            self.assertNotIn("FORGED_SOURCE_AGGREGATE", json.dumps(value))
            self.assertEqual(
                value["plan"]["research"]["information_study"]["status"], "observed"
            )
        self.assertEqual(state, saved)

    def test_direct_and_released_manual_requests_strip_nested_research_metadata(self):
        state = trace_state()
        state["rounds"] = [None]
        state["objective"]["graph"]["extra"] = [
            {
                "information_trace": ["RAW_NESTED_OBJECTIVE_TRACE"],
                "informationStudy": "FORGED_NESTED_OBJECTIVE_STUDY",
                "public_metadata": "keep",
            }
        ]
        state["baseline"]["graph"]["nodes"][0]["informationTrace"] = (
            "RAW_NESTED_SOURCE_TRACE"
        )
        state["baseline"]["graph"]["nodes"][0]["information_study"] = (
            "FORGED_NESTED_SOURCE_STUDY"
        )
        state["attempts"][0]["graph"]["nodes"][0]["informationTrace"] = (
            "RAW_NESTED_PARENT_TRACE"
        )
        state["attempts"][0]["graph"]["nodes"][0]["informationStudy"] = (
            "FORGED_NESTED_PARENT_STUDY"
        )
        saved = deepcopy(state)
        for strategy in ("direct", "released"):
            with self.subTest(strategy=strategy):
                value = manual(strategy, state)
                objective = value["context"]["objective"]["graph"]
                self.assertEqual(objective["extra"], [{"public_metadata": "keep"}])
                self.assertIn(
                    "c001", {row["id"] for row in value["context"]["parents"]}
                )
                encoded = json.dumps(value)
                for forbidden in (
                    "RAW_NESTED_OBJECTIVE_TRACE",
                    "FORGED_NESTED_OBJECTIVE_STUDY",
                    "RAW_NESTED_SOURCE_TRACE",
                    "FORGED_NESTED_SOURCE_STUDY",
                    "RAW_NESTED_PARENT_TRACE",
                    "FORGED_NESTED_PARENT_STUDY",
                ):
                    self.assertNotIn(forbidden, encoded)
        self.assertEqual(state, saved)

    def test_builtin_project_materializes_research_only_by_explicit_strategy(self):
        config = {
            "version": 1,
            "mode": "single",
            "intent": "smoke",
            "adapter": "matf-arch",
            "assets": "matf-arch-v1",
            "budget": {"rounds": 2, "batch": 2, "repeats": 1},
            "selection": "exact-preferred",
        }
        with patch("ispopt.explore.matf.Matf") as constructor:
            for strategy in ("released", "direct", "research"):
                project = Project({**config, "strategy": strategy}, Path("."))
                project.load_adapter(trust_plugin=False)
                constructor.assert_called_with(
                    research=strategy == "research", development_interventions=False
                )
                self.assertEqual(
                    "planner:information" in project.frozen(), strategy == "research"
                )
            opted_in = Project(
                {
                    **config,
                    "strategy": "research",
                    "leadResearch": {
                        "version": 2,
                        "brief": "Compare alternatives on frozen development inputs.",
                        "lead": "local",
                        "maxActionsPerRound": 6,
                        "developmentInterventions": True,
                    },
                },
                Path("."),
            )
            opted_in.load_adapter(trust_plugin=False)
            constructor.assert_called_with(
                research=True, development_interventions=True
            )

    def test_builtin_research_attaches_trace_from_cached_development_only(self):
        import numpy as np
        from ispopt.explore.matf import Matf

        frame = SimpleNamespace(
            current=np.array([[20, 20], [20, 20]], dtype=np.int32),
            reference=np.array([[32, 32], [32, 32]], dtype=np.int32),
        )
        fine = SimpleNamespace(
            current=np.array([[19, 19], [20, 20]], dtype=np.int32),
            reference=frame.reference,
            confidence=np.ones((2, 2), dtype=np.int32),
        )
        middle = SimpleNamespace(
            temporal_delta=np.array([[-3]], dtype=np.int32),
            confidence=np.array([[2]], dtype=np.int32),
        )
        output = np.array([[21, 21], [22, 22]], dtype=np.int32)
        sample = [(output, (fine, middle), False)]
        original, *_ = graphs()
        for enabled in (False, True):
            with self.subTest(research=enabled):
                adapter = Matf(research=enabled)
                adapter._development = ([frame], sample, {})
                with (
                    patch("ispopt.explore.matf.arch.load", return_value=original),
                    patch.object(adapter, "normalize", return_value=original),
                    patch.object(
                        adapter, "evaluate", return_value=reading(100)
                    ) as evaluator,
                ):
                    _, baseline = adapter.baseline()
                evaluator.assert_called_once_with(original)
                trace = baseline["diagnostics"].get("information_trace")
                if not enabled:
                    self.assertIsNone(trace)
                    continue
                self.assertEqual(
                    trace["columns"], adapter.objective["information_columns"]
                )
                self.assertEqual(
                    {tuple(row) for row in trace["rows"]},
                    {(20, 32, 19, 32, 1, -3, 2, 21), (20, 32, 20, 32, 1, -3, 2, 22)},
                )

    def test_freeze_records_research_implementation_only_for_opt_in(self):
        for strategy in ("released", "research"):
            with self.subTest(strategy=strategy), TemporaryDirectory() as directory:
                root = Path(directory).resolve()
                (root / "adapter.py").write_text("fixture")
                assets = {}
                for name in (
                    "original",
                    "iq",
                    "train",
                    "development",
                    "holdout",
                    "quality",
                    "area_tool",
                ):
                    assets[name] = name + ".txt"
                    (root / assets[name]).write_text("fixture")
                project = Project(
                    {
                        "version": 1,
                        "mode": "comparison",
                        "intent": "smoke",
                        "adapter": "trusted:adapter.py:create",
                        "assets": assets,
                        "strategy": strategy,
                        "budget": {"rounds": 2, "batch": 2, "repeats": 1},
                        "selection": "exact-preferred",
                    },
                    root,
                )
                hashes = project.frozen()
                self.assertEqual(
                    project.groups(),
                    [
                        {
                            "id": "direct-01",
                            "arm": "direct",
                            "repeat": 1,
                            "strategy": "direct",
                        },
                        {
                            "id": "system-01",
                            "arm": "system",
                            "repeat": 1,
                            "strategy": strategy,
                        },
                    ],
                )
                for name in (
                    "research",
                    "challenges",
                    "inquiry",
                    "research_agenda",
                    "intcode",
                    "parser",
                    "source_math",
                    "contrasts",
                    "parameter_flow",
                    "information",
                ):
                    self.assertEqual(
                        "planner:" + name in hashes, strategy == "research"
                    )


if __name__ == "__main__":
    unittest.main()
