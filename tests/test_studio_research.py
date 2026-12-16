"""Retrospective research data may use completed development readings only."""

from copy import deepcopy
import json
import unittest
from unittest.mock import patch

from ispopt.explore.engine import fingerprint
from ispopt.studio.data import Names, _baseline, _group
from ispopt.studio.research import group_research
from ispopt.workflow.hypothesis import design_evidence


def node(name, source, body, offsets=((0, 0),), *, t=0, bits=16):
    return {
        "id": name,
        "kind": "map",
        "level": 0,
        "bits": bits,
        "signed": False,
        "t": t,
        "body": body,
        "inputs": [{"source": source, "dy": y, "dx": x} for y, x in offsets],
    }


def graph(*nodes):
    return {"version": 1, "nodes": list(nodes), "output": nodes[-1]["id"]}


def row(key, actual, *, when=0, parent=None, observed=None, site=None, cost=80):
    item = {
        "id": key,
        "round": when,
        "slot": 1,
        "status": "baseline" if key == "original" else "scored",
        "category": "exact",
        "graph": actual,
        "hypothesis": "PRIVATE_HYPOTHESIS",
        "evaluation": {
            "passes": True,
            "exact": True,
            "cost": cost,
            "error": {"max": 0},
            "diagnostics": {"audit": {"details": "PRIVATE_DIAGNOSTICS"}},
        },
    }
    if parent:
        item["parent"] = parent
    if observed is not None:
        diagnostics = item["evaluation"]["diagnostics"]
        diagnostics["fixed_probes"] = {
            "image_probe_summary": {"motion_high": {"max": observed}},
            "max_error_positions": [
                {"probe": "motion_high", "position_yx": site, "abs_error": observed}
            ],
        }
    return item


def state(baseline, attempts=(), turns=()):
    return {
        "task": "fixture",
        "baseline": baseline,
        "attempts": list(attempts),
        "rounds": list(turns),
        "objective": {
            "graph": {
                "input_frames": ["sensitive_plane"],
                "input_ranges": {"sensitive_plane": [0, 1023]},
            },
            "external_probe_limits": {"output_max_delta": 12},
        },
        "audit": {"evaluation": "PRIVATE_AUDIT"},
        "locked": {"id": "c900", "reason": "PRIVATE_LOCKED"},
        "pending": {"provider": "PRIVATE_PROVIDER"},
    }


class StudioResearchTests(unittest.TestCase):
    def test_inquiry_uses_raw_completed_attempts_and_exports_only_public_links(self):
        def inquiry(relation, *sources):
            return {
                "relation": relation,
                "sources": list(sources),
                "principle": "PRIVATE_PRINCIPLE",
                "assumption": "PRIVATE_ASSUMPTION",
                "counterexample": "PRIVATE_COUNTEREXAMPLE",
            }

        base = graph(node("out", "sensitive_plane", "return p[0];"))
        original = row("original", base)
        failed = row("c001", None, when=1, parent="original")
        failed.update(
            status="error", category="error", proposal={"inquiry": inquiry("new")}
        )
        del failed["evaluation"]
        legacy = row("c002", base, when=1, parent="original")
        legacy["slot"] = 2
        retry = row("c003", base, when=2, parent="original", cost=90)
        retry["proposal"] = {
            "inquiry": inquiry("retry", "h001"),
            "design": {
                "version": 1,
                "structure_family": "arithmetic",
                "expected_delta": {
                    "logic": None,
                    "memory": None,
                    "traffic": None,
                    "total": -1,
                },
                "preserved_invariants": ["sample_exact"],
                "falsifier": {"metric": "total_delta", "op": "ge", "threshold": 0},
                "affected_paths": [["out"]],
            },
        }
        retry["designEvidence"] = design_evidence(retry, original)
        refine = row("c004", base, when=3, parent="c002")
        refine["proposal"] = {"inquiry": inquiry("refine", "h001")}
        unclaimed = row("c997", base, when=3, parent="original")
        reserved = row("c998", base, when=3, parent="original")
        reserved["status"] = "reserved"
        pending = row("c999", base, when=4, parent="original")
        for attempt in (unclaimed, reserved, pending):
            attempt["proposal"] = {"inquiry": inquiry("new")}
        ledger = state(
            original,
            [pending, refine, legacy, retry, failed, unclaimed, reserved],
            [
                {"round": 1, "attempts": ["c001", "c002"]},
                {"round": 2, "attempts": ["c003"]},
                {"round": 3, "attempts": ["c004", "c998"]},
            ],
        )
        before = deepcopy(ledger)
        for public in (False, True):
            inquiry_result = group_research(ledger, Names(public))["inquiry_graph"]
            self.assertEqual(1, inquiry_result["version"])
            self.assertEqual(
                [{"source": "h001", "target": "h004", "relation": "refine"}],
                inquiry_result["edges"],
            )
            first, second, third = inquiry_result["nodes"]
            self.assertEqual(
                ("h001", "new", ["c001", "c003"], "c003"),
                tuple(first[key] for key in ("id", "relation", "attempts", "latest")),
            )
            self.assertEqual("prediction_failed", first["status"])
            self.assertEqual(
                ("unlinked", ["c002"]), (second["relation"], second["attempts"])
            )
            self.assertEqual(
                (["h001"], ["c004"]), (third["sources"], third["attempts"])
            )
            encoded = json.dumps(inquiry_result)
            for secret in (
                "PRIVATE",
                "sensitive_plane",
                "proposal",
                "graph",
                "c997",
                "c998",
                "c999",
            ):
                self.assertNotIn(secret, encoded)
        self.assertEqual(before, ledger)

    def test_inquiry_can_show_a_failed_implementation_without_other_observations(self):
        original = row("original", None)
        failed = {"id": "c001", "round": 1, "status": "invalid", "category": "invalid"}
        ledger = state(original, [failed], [{"round": 1, "attempts": ["c001"]}])
        study = group_research(ledger, Names(False))
        self.assertEqual("observed", study["status"])
        self.assertEqual({}, study["candidates"])
        (hypothesis,) = study["inquiry_graph"]["nodes"]
        self.assertEqual("unlinked", hypothesis["relation"])
        self.assertEqual("implementation_failed", hypothesis["status"])
        self.assertEqual([], study["inquiry_graph"]["edges"])
        ledger["rounds"] = []
        self.assertNotIn("inquiry_graph", group_research(ledger, Names(False)))

    def test_inquiry_omits_ambiguous_ids_among_completed_attempts(self):
        base = graph(node("out", "sensitive_plane", "return p[0];"))
        first = row("c001", base, when=1, parent="original", cost=70)
        declaration = {
            "relation": "new",
            "sources": [],
            "principle": "reuse a local transform",
            "assumption": "its input range is unchanged",
            "counterexample": "a clipped output differs",
        }
        first["proposal"] = {"inquiry": declaration}
        conflicting = row("c001", base, when=2, parent="original", cost=60)
        refinement = row("c002", base, when=2, parent="original")
        refinement["proposal"] = {
            "inquiry": {**declaration, "relation": "refine", "sources": ["h001"]}
        }
        reserved = {**refinement, "status": "reserved"}
        ledger = state(
            row("original", base),
            [first, conflicting, refinement, reserved],
            [
                {"round": 1, "attempts": ["c001"]},
                {"round": 2, "attempts": ["c001", "c002"]},
            ],
        )
        study = group_research(ledger, Names(False))
        inquiry = study["inquiry_graph"]
        self.assertEqual([], inquiry["edges"])
        (remaining,) = inquiry["nodes"]
        self.assertEqual(
            ("h002", "unlinked", ["c002"]),
            (remaining["id"], remaining["relation"], remaining["attempts"]),
        )
        first_change = study["candidates"]["c001"]["parent_transition"][
            "resource_changes"
        ]
        self.assertEqual(70, first_change["total"]["after"])

    def test_baseline_information_exports_only_recomputed_anonymous_statistics(self):
        base = graph(node("out", "sensitive_plane", "return p[0];"))
        ledger = state(row("original", base))
        columns = [
            "exposure_flag",
            "noise_signature",
            "unique_signal",
            "original_output",
        ]
        ledger["objective"]["information_columns"] = columns
        ledger["objective"]["quality_limits"] = {"pixel_vs_original_max": 5}
        diagnostics = ledger["baseline"]["evaluation"]["diagnostics"]
        diagnostics["information_trace"] = {
            "version": 1,
            "columns": columns,
            "rows": [[0, 0, 731, 0], [0, 1, 732, 10], [1, 0, 733, 20], [1, 1, 734, 30]],
            "reading_note": "UNTRUSTED_TEXT",
        }
        diagnostics["information_study"] = {
            "coverage": {"rows": 999999},
            "note": "FORGED_STUDY",
        }
        for public in (False, True):
            study = group_research(ledger, Names(public))["baseline"][
                "information_study"
            ]
            self.assertEqual(
                {
                    "version",
                    "status",
                    "coverage",
                    "exact",
                    "bounded",
                    "limitations",
                    "state_interfaces",
                },
                set(study),
            )
            self.assertEqual(
                {
                    "rows": 4,
                    "signal_columns": 3,
                    "subsets_examined": 8,
                    "full_signal_buckets": 4,
                    "one_to_one_columns": [2],
                },
                study["coverage"],
            )
            exact = study["exact"]
            self.assertEqual(
                [[2], [0, 1]], [item["columns"] for item in exact["minimal"]]
            )
            self.assertEqual(10, exact["conflict"]["minimum_worst_case_error"])
            self.assertEqual([1], exact["conflict"]["columns"])
            self.assertEqual(5, study["bounded"]["max_error"])
            self.assertEqual(
                [[2], [0]], [item["columns"] for item in study["bounded"]["minimal"]]
            )
            unit = study["state_interfaces"]["exact"][0]
            self.assertEqual([0], unit["encoded"])
            self.assertEqual([1], unit["retained"])
            self.assertEqual(2, unit["clique_lower_bound"])
            self.assertEqual(2, unit["coloring_upper_bound"])
            output = json.dumps(study)
            for secret in (*columns, "731", "UNTRUSTED_TEXT", "FORGED_STUDY", "999999"):
                self.assertNotIn(secret, output)

    def test_information_needs_the_matching_original_development_trace(self):
        base = graph(node("out", "sensitive_plane", "return p[0];"))
        candidate = row("c001", base, when=1, parent="original")
        ledger = state(
            row("original", base), [candidate], [{"round": 1, "attempts": ["c001"]}]
        )
        diagnostics = ledger["baseline"]["evaluation"]["diagnostics"]
        columns = ["declared_feature", "original_output"]
        ledger["objective"]["information_columns"] = columns
        trace = {"version": 1, "columns": columns, "rows": [[0, 0], [0, 4]]}
        candidate["evaluation"]["diagnostics"]["information_trace"] = trace
        self.assertNotIn(
            "information_study", group_research(ledger, Names(True))["baseline"]
        )
        diagnostics["information_trace"] = {
            **trace,
            "columns": ["different_feature", "original_output"],
        }
        self.assertNotIn(
            "information_study", group_research(ledger, Names(True))["baseline"]
        )
        diagnostics["information_trace"] = {**trace, "rows": [[0, 1, 2]]}
        self.assertNotIn(
            "information_study", group_research(ledger, Names(True))["baseline"]
        )
        diagnostics["information_trace"] = trace
        ledger["baseline"]["evaluation"]["exact"] = False
        self.assertNotIn(
            "information_study", group_research(ledger, Names(True))["baseline"]
        )

    def test_interface_state_study_keeps_only_anonymous_summary_fields(self):
        base = graph(node("out", "sensitive_plane", "return p[0];"))
        ledger = state(row("original", base))
        cut = {
            "encoded": [0],
            "retained": [1],
            "max_error": 0,
            "distinct_states": 4,
            "contexts": 3,
            "tested_pairs": 3,
            "incompatible_pairs": 2,
            "clique_lower_bound": 2,
            "coloring_upper_bound": 3,
            "interval_state_minimum": 4,
            "reused_states": 2,
        }
        aggregate = {
            "status": "observed",
            "coverage": {"rows": 4},
            "limitations": [],
            "exact": {
                "max_error": 0,
                "minimal_count": 0,
                "minimal": [],
                "conflict": None,
            },
            "bounded": None,
            "state_interfaces": {
                "exact": [
                    {**cut, "row_examples": [[99649]], "note": "UNVERIFIED_PRIVATE"},
                    cut,
                    cut,
                ],
                "bounded": [],
                "secret": "UNVERIFIED_TRACK",
            },
        }
        with patch("ispopt.studio.research._signal_study", return_value=aggregate):
            report = group_research(ledger, Names(False))["baseline"][
                "information_study"
            ]
        self.assertEqual(
            {"exact": [cut, cut], "bounded": []}, report["state_interfaces"]
        )
        self.assertNotIn("UNVERIFIED", json.dumps(report))
        self.assertNotIn("99649", json.dumps(report))

    def test_group_integrates_development_only_and_does_not_mutate_state(self):
        source = graph(node("out", "sensitive_plane", "return p[0];"))
        child = graph(node("out", "sensitive_plane", "return p[0] / 2;"))
        seen = row(
            "c001", child, when=1, parent="original", observed=27, site=[1, 2], cost=70
        )
        repair = row(
            "c002", source, when=2, parent="c001", observed=8, site=[1, 2], cost=72
        )
        unfinished = row(
            "c900", source, when=3, parent="c002", observed=99, site=[2, 2]
        )
        unclaimed = row("c901", source, when=2, parent="c001", observed=96, site=[4, 5])
        turns = [{"round": 1, "attempts": ["c001"]}, {"round": 2, "attempts": ["c002"]}]
        ledger = state(
            row("original", source), [seen, repair, unfinished, unclaimed], turns
        )
        copy = deepcopy(ledger)
        names = Names(False)
        baseline, base_graph = _baseline(ledger, names)
        group = _group(ledger, {"id": "system1"}, base_graph, names, None, baseline)
        research = group["research"]
        self.assertEqual(ledger, copy)
        self.assertEqual(1, research["version"])
        self.assertTrue(research["retrospective"])
        self.assertEqual({"c001", "c002"}, research["candidates"].keys())
        comparison = research["candidates"]["c002"]["parent_transition"]
        self.assertEqual("parent:c001:c002", comparison["evidence_id"])
        self.assertEqual("single_node", comparison["attribution"])
        self.assertEqual(2, comparison["resource_changes"]["total"]["delta"])
        (observation,) = comparison["gate_comparisons"]
        self.assertEqual("recovered", observation["status"])
        self.assertEqual([1, 2], observation["peak_positions"]["before"])
        self.assertEqual("same_position", observation["peak_positions"]["status"])
        self.assertNotIn("PRIVATE", json.dumps(research))
        self.assertNotIn("c900", json.dumps(research))

    def test_private_parameter_binding_keeps_links_without_values(self):
        kernel = (
            "int value = p[0] + 10; int threshold = value + t * 3; "
            "int residual = (value - 2 * t) / 3; return threshold + residual;"
        )
        base = graph(
            node("sensitive_estimate", "sensitive_plane", kernel, t=751),
            node("sensitive_result", "sensitive_estimate", "return p[0];"),
        )
        new = graph(node("sensitive_result", "sensitive_plane", kernel, t=-982))
        suspect = row("c001", new, when=1, parent="original", observed=23, site=[2, 3])
        suspect["evaluation"]["diagnostics"]["fixed_probes"]["image_probe_summary"][
            "edge_shifted"
        ] = {"max": 36}
        repair_graph = deepcopy(new)
        repair_graph["nodes"][0]["t"] = 751
        repair = row(
            "c002", repair_graph, when=2, parent="c001", observed=0, site=[2, 3]
        )
        repair["evaluation"]["diagnostics"]["fixed_probes"]["image_probe_summary"][
            "edge_shifted"
        ] = {"max": 0}
        ledger = state(
            row("original", base),
            [suspect, repair],
            [{"round": 1, "attempts": ["c001"]}, {"round": 2, "attempts": ["c002"]}],
        )
        private = Names(False)
        result = group_research(ledger, private)
        candidate = result["candidates"]["c001"]
        (binding,) = candidate["parameter_bindings"]
        self.assertEqual(
            private.node(("sensitive_estimate", 1)), binding["source_node"]
        )
        self.assertEqual(private.node(("sensitive_result", 1)), binding["target_node"])
        experiment = candidate["next_experiment"]
        self.assertEqual("parameter_binding_test", experiment["kind"])
        self.assertEqual("other_fused_path_change", experiment["rival"])
        self.assertEqual("all_checks_recover", experiment["prediction"])
        self.assertEqual(
            {"edge_shifted", "motion_high"},
            {check["probe"] for check in experiment["checks"]},
        )
        field = result["candidates"]["c002"]["parent_transition"]["controls"][
            "isolated_field"
        ]
        self.assertEqual("t", field["field"])
        self.assertIsNone(field["before"])
        self.assertIsNone(field["after"])
        self.assertEqual([], result["candidates"]["c002"]["retest_priorities"])
        encoded = json.dumps(result, allow_nan=False)
        for secret in (
            "PRIVATE",
            "sensitive_",
            "751",
            "982",
            "reference_value",
            "candidate_value",
        ):
            self.assertNotIn(secret, encoded)
        public = group_research(ledger, Names(True))["candidates"]["c001"]
        self.assertEqual(751, public["next_experiment"]["reference_value"])
        self.assertEqual(-982, public["parameter_bindings"][0]["candidate_value"])

    def test_original_rounding_witness_keeps_archive_values_only(self):
        equation = "p[0] + 4*p[1] + 6*p[2] + 4*p[3] + p[4]"
        horizontal = node(
            "PRIVATE_X",
            "sensitive_plane",
            f"return {equation};",
            tuple((0, x) for x in range(-2, 3)),
            bits=14,
        )
        vertical = node(
            "PRIVATE_Y",
            "PRIVATE_X",
            f"return ({equation} + 128)/256;",
            tuple((y, 0) for y in range(-2, 3)),
            bits=10,
        )
        ledger = state(row("original", graph(horizontal, vertical)))
        archived = group_research(ledger, Names(True))["baseline"]["items"][0]
        self.assertEqual("already_separated", archived["kind"])
        witness = archived["rounding_witness"]
        self.assertNotEqual(witness["original_result"], witness["alternative_result"])
        self.assertEqual(6, archived["axes"][0]["taps"][2][1])
        private = group_research(ledger, Names(False))["baseline"]["items"][0]
        self.assertEqual({"axis": "x", "tap_count": 5}, private["axes"][0])
        self.assertEqual({"alternative", "basis"}, private["rounding_witness"].keys())
        self.assertNotIn("PRIVATE", json.dumps(private))
        self.assertNotIn("sensitive_plane", json.dumps(private))

    def test_binding_prioritizes_measured_losses_of_required_responses(self):
        kernel = (
            "int value = p[0] + 10; int threshold = value + t * 3; "
            "int residual = (value - 2 * t) / 3; return threshold + residual;"
        )
        base = graph(
            node("estimate", "sensitive_plane", kernel, t=14),
            node("result", "estimate", "return p[0];"),
        )
        fused = graph(node("result", "sensitive_plane", kernel, t=0))
        original = row("original", base)
        suspect = row(
            "c001", fused, when=1, parent="original", observed=23, site=[2, 3]
        )
        ledger = state(original, [suspect], [{"round": 1, "attempts": ["c001"]}])
        responses = {
            "coarse_intervention_min_changed_pixels": 8,
            "moving_patch_min_low_response": 0.5,
            "static_reference_min_response": 0.5,
        }
        ledger["objective"]["external_probe_limits"].update(
            responses, flash_max_response=1
        )
        original["evaluation"]["diagnostics"]["fixed_probes"] = {
            "interventions": {**responses, "flash_max_response": 0.3}
        }
        suspect["evaluation"]["diagnostics"]["fixed_probes"]["interventions"] = {
            **dict.fromkeys(responses, 0),
            "flash_max_response": 4,
        }
        experiment = group_research(ledger, Names(True))["candidates"]["c001"][
            "next_experiment"
        ]
        self.assertEqual("all_checks_recover", experiment["prediction"])
        self.assertEqual(
            set(responses), {gate["measure"] for gate in experiment["checks"]}
        )
        for gate in experiment["checks"]:
            self.assertEqual("min", gate["direction"])
            self.assertEqual(0, gate["observed"])
            self.assertEqual(responses[gate["measure"]], gate["original"])

    def test_schedule_retro_reads_only_verified_completed_development_cells(self):
        def program(t, storage):
            kernel = node("filter", "sensitive_plane", "return p[0] + t;", t=t)
            kernel["storage"] = storage
            return graph(kernel, node("out", "filter", "return p[0];"))

        base = row("original", program(0, "frame"), cost=100)
        a1 = row("c001", program(0, "line"), when=1, parent="original", cost=86)
        b1 = row("c002", program(1, "line"), when=2, parent="original", cost=66)
        b0 = row("c003", program(1, "frame"), when=3, parent="original", cost=80)
        for item in (base, a1, b1, b0):
            item["hash"] = fingerprint(item["graph"])
        ledger = state(
            base,
            [a1, b1, b0],
            [
                {"round": 1, "attempts": ["c001"]},
                {"round": 2, "attempts": ["c002"]},
            ],
        )
        study = group_research(ledger, Names(False))["schedule_study"]
        self.assertEqual("partial", study["status"])
        self.assertIsNone(study["cells"]["B0"])
        self.assertEqual(
            {"compute_at_1": -20, "schedule_at_A": -14}, study["contrasts"]
        )
        self.assertNotIn("next_control", study)
        self.assertNotIn(base["hash"], json.dumps(study))
        ledger["rounds"].append({"round": 3, "attempts": ["c003"]})
        study = group_research(ledger, Names(False))["schedule_study"]
        self.assertEqual("complete", study["status"])
        self.assertEqual(0, study["contrasts"]["interaction"])
        b0["evaluation"]["passes"] = False
        study = group_research(ledger, Names(False))["schedule_study"]
        self.assertEqual(
            {"id": "c003", "status": "ineligible", "cost": 80}, study["cells"]["B0"]
        )
        self.assertNotIn("compute_at_0", study["contrasts"])
        b1["hash"] = "0" * 64
        self.assertNotIn("schedule_study", group_research(ledger, Names(False)))

    def test_distinct_groups_cannot_supply_a_missing_actual_parent(self):
        base = graph(node("out", "sensitive_plane", "return p[0];"))
        parent = row("c001", base, when=1, parent="original", observed=27, site=[1, 2])
        repair = row("c002", base, when=2, parent="c001", observed=8, site=[1, 2])
        names = Names(False)
        group_research(state(row("original", base), [parent], [{"round": 1}]), names)
        isolated = group_research(
            state(row("original", base), [repair], [{"round": 2}]), names
        )
        comparison = isolated["candidates"]["c002"]["parent_transition"]
        self.assertIsNone(comparison["resource_changes"]["total"]["before"])
        self.assertEqual([], comparison["gate_comparisons"])
        self.assertEqual([], isolated["sibling_contrasts"])


if __name__ == "__main__":
    unittest.main()
