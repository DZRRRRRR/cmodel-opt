"""Validate frozen regression, sample, design, and measurement-risk controls."""

from copy import deepcopy
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
import os
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import test_workflow_autonomous as fixtures
from test_workflow_provenance import seal

from ispopt.explore.engine import Engine, fingerprint, read_json
from ispopt.studio.__main__ import html_document, json_payload
from ispopt.workflow.__main__ import main as cli_main
from ispopt.workflow.assurance import (
    check_holdout,
    check_probes,
    check_public,
    contract,
    development_checks,
    freeze_probes,
    historical_checks,
    probe_id,
    probe_passes,
)
from ispopt.workflow.autonomous import Blocked, execute
from ispopt.workflow.learning import frontier_archive
from ispopt.workflow.verification import verify_delivery

CASE = "8" * 64
PROFILE = {
    "version": 1,
    "developmentSamples": 4,
    "holdoutSamples": 8,
    "sampleUnit": "samples",
    "requireDesign": True,
    "regressions": [{"caseHash": CASE, "metric": "max", "limit": 2}],
    "maxRelativeCostUncertainty": 0.25,
}
ADAPTER = """
class Adapter:
    name = "assurance_fixture"
    objective = {
        "quality_limits": {"mae": 2, "p99": 4, "max": 5},
        "cost_model": {"unit": "weighted_llvm_ir_proxy"},
        "audit_sample_unit": "samples",
        "assurance": PROFILE,
    }

    def identity(self):
        return {"assurance_fixture": 1}

    def baseline(self):
        graph = {"nodes": [{"id": "fixture", "body": "fixture_original"}], "output": "fixture"}
        return graph, self.evaluate(graph)

    def normalize(self, graph):
        return graph

    def evaluate(self, graph):
        name = graph["nodes"][0]["body"]
        original = name == "fixture_original"
        ordinary_failure = name == "fixture_1"
        untruthful_pass = name == "fixture_6"
        prior_error = 4 if ordinary_failure or untruthful_pass else 0
        errors = {"mae": 1, "p99": 2, "max": 4} if ordinary_failure else {"mae": 0, "p99": 0, "max": 0}
        diagnostics = {
            "development_sample_count": 3 if name == "fixture_2" else BASE_COUNT if original else 4,
            "regressions": {CASE: prior_error},
            "cost_uncertainty": {"method": "sensitivity", "relative": 0.8 if name == "fixture_3" else 0.1},
            "resource_components": {"memory": 75 if original else 55, "logic": 25, "traffic": 20},
            "quality_margins": [{"scope": "edge", "measure": "max", "limit": 2,
                                 "margin": -2 if ordinary_failure else 2}],
        }
        return {"cost": 100 if original else 80, "passes": not ordinary_failure,
                "exact": not ordinary_failure, "error": errors, "diagnostics": diagnostics}

    def audit(self, graph, seed):
        return self.evaluate(graph or self.baseline()[0]), AUDIT_COUNT


def create(config, root):
    return Adapter()
"""

PROVIDER = """
import json
from pathlib import Path
import sys

root = Path(__file__).parent
request = json.load(sys.stdin)
number = request["context"]["round"]
with (root / "provider-calls.log").open("a") as file:
    file.write(json.dumps({"round": number, "guided": "autonomy" in request["plan"]}) + "\\n")
candidates = []
for slot in range(request["slots"]):
    suffix = "_sibling" if slot else ""
    proposal = {
        "parent": "original", "hypothesis": "PRIVATE_ASSURANCE_PROPOSAL",
        "graph": {"nodes": [{"id": "fixture", "body": f"fixture_{number}{suffix}"}],
                  "output": "fixture"},
    }
    if (number != 4 and not QUEUE) or (QUEUE and slot != 0):
        proposal["design"] = {
            "version": 1, "structure_family": "other",
            "affected_paths": [["not_a_node" if number == 5 else "fixture"]],
            "expected_delta": {"logic": 0, "memory": -90, "traffic": 0, "total": -90},
            "preserved_invariants": ["interface"],
            "falsifier": {"metric": "total_delta", "op": "ge", "threshold": -50},
        }
    candidates.append(proposal)
json.dump({"candidates": candidates}, sys.stdout)
"""


class AssuranceUnitTests(unittest.TestCase):
    def test_signed_intervention_limits_work_for_minimum_and_maximum(self):
        limits = {"static_reference_min_response": -4, "custom_max_bias": -0.5}
        original = {"static_reference_min_response": -3, "custom_max_bias": -2}
        rules = freeze_probes(limits, original)
        lower, upper = map(probe_id, limits)
        self.assertEqual(
            rules[lower], {"direction": "min", "limit": -4, "baseline": -3}
        )
        self.assertEqual(
            rules[upper], {"direction": "max", "limit": -0.5, "baseline": -2}
        )
        self.assertTrue(probe_passes(rules, {lower: -4, upper: -0.5}))
        self.assertFalse(probe_passes(rules, {lower: -5, upper: -0.5}))
        self.assertFalse(probe_passes(rules, {lower: -4, upper: -0.25}))

    def test_frozen_error_ceilings_remain_nonnegative(self):
        for name in (
            "output_max_delta",
            "mae",
            "pixel_vs_original_max",
            "scene_vs_original_mae",
        ):
            with (
                self.subTest(name=name),
                self.assertRaisesRegex(ValueError, "nonnegative upper limit"),
            ):
                freeze_probes({name: -1}, {name: -2})
        image = probe_id("output_max_delta")
        with self.assertRaisesRegex(ValueError, "nonnegative upper limit"):
            check_probes({image: {"direction": "min", "limit": 1, "baseline": 2}})
        rules = freeze_probes({"output_max_delta": 1}, {"output_max_delta": 0})
        with self.assertRaisesRegex(ValueError, "negative image error"):
            probe_passes(rules, {image: -1})
        count = "coarse_intervention_min_changed_pixels"
        with self.assertRaisesRegex(ValueError, "nonnegative lower limit"):
            freeze_probes({count: -1}, {count: 1})
        rules = freeze_probes({count: 0}, {count: 1})
        with self.assertRaisesRegex(ValueError, "negative magnitude or count"):
            probe_passes(rules, {probe_id(count): -1})

    def controls(self):
        return contract(
            {"assurance": deepcopy(PROFILE), "audit_sample_unit": "samples"}
        )

    def reading(self, count=4, result=0, risk=0.1):
        return {
            "diagnostics": {
                "development_sample_count": count,
                "regressions": {CASE: result},
                "cost_uncertainty": {"method": "calibration", "relative": risk},
            }
        }

    def test_declaration_is_optional_and_rejects_ambiguous_sample_or_regression_identity(
        self,
    ):
        self.assertIsNone(contract({}))
        self.assertEqual(self.controls(), PROFILE)
        for changes in (
            {"version": True},
            {"developmentSamples": 0},
            {"sampleUnit": "frame_pairs"},
            {"requireDesign": 1},
            {"maxRelativeCostUncertainty": 1.1},
            {"regressions": [*PROFILE["regressions"], *PROFILE["regressions"]]},
        ):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                contract(
                    {
                        "assurance": {**PROFILE, **changes},
                        "audit_sample_unit": "samples",
                    }
                )

    def test_development_coverage_uncertainty_and_public_recomputation(self):
        profile = self.controls()
        failed = development_checks(self.reading(result=3), profile)
        self.assertEqual(failed["failed"], [CASE])
        check_public(failed, profile, scored=True, passes=False)
        with self.assertRaisesRegex(ValueError, "required regression failed"):
            check_public(failed, profile, scored=True, passes=True)
        with self.assertRaisesRegex(ValueError, "contradictory"):
            check_public({**failed, "failed": []}, profile, scored=True, passes=False)
        risky = development_checks(self.reading(risk=0.6), profile)
        with self.assertRaisesRegex(ValueError, "outside cost risk"):
            check_public(risky, profile, scored=True, passes=False)
        with self.assertRaisesRegex(ValueError, "wrong development coverage"):
            development_checks(self.reading(count=3), profile)
        for field in ("regressions", "cost_uncertainty"):
            missing = self.reading()
            del missing["diagnostics"][field]
            with self.subTest(field=field), self.assertRaises(ValueError):
                development_checks(missing, profile)

    def test_holdout_count_is_exact_and_historical_gate_uses_worst_prior_margin(self):
        profile = self.controls()
        check_holdout(8, profile)
        for count in (True, 0, 7, 9):
            with self.subTest(count=count), self.assertRaises(ValueError):
                check_holdout(count, profile)

        def attempt(category, *margins):
            return {
                "category": category,
                "evaluation": {
                    "diagnostics": {
                        "quality_margins": [
                            {
                                "scope": scope,
                                "measure": "max",
                                "limit": 2,
                                "margin": margin,
                            }
                            for scope, margin in margins
                        ],
                    }
                },
            }

        history = [
            attempt("quality_failed", ("edge", -2), ("continuity", -1)),
            attempt("quality_failed", ("edge", -1), ("corner", -2)),
            attempt("error", ("ignored", -1)),
        ]
        current = attempt("exact", ("edge", 1), ("edge", -1), ("corner", 0))
        self.assertEqual(
            historical_checks(history, current),
            {
                "previouslyFailed": 3,
                "passed": 1,
                "failed": 1,
                "unmeasured": 1,
            },
        )


class AssuranceIntegrationTests(unittest.TestCase):
    setUp = fixtures.AutonomousTests.setUp
    write_project = fixtures.AutonomousTests.write_project
    prepare = fixtures.AutonomousTests.prepare
    resume = fixtures.AutonomousTests.resume
    calls = fixtures.AutonomousTests.calls

    def fixture(self, *, base_count=4, audit_count=8, queue=False):
        (self.path / "adapter.py").write_text(
            f"PROFILE = {PROFILE!r}\nCASE = {CASE!r}\nBASE_COUNT = {base_count}\n"
            f"AUDIT_COUNT = {audit_count}\n{ADAPTER}"
        )
        self.provider.write_text(f"QUEUE = {queue!r}\n{PROVIDER}")

    def cli(self, *args):
        stdout, stderr = StringIO(), StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            result = cli_main([str(arg) for arg in args])
        return result, json.loads((stdout.getvalue() or stderr.getvalue()).strip())

    def rewrite_evidence(self, nodes):
        studio_path = self.delivery / "studio.json"
        studio = read_json(studio_path)
        studio["cases"][0]["evidence"] = nodes
        (self.delivery / "nodes.json").write_text(json_payload(nodes) + "\n")
        studio_path.write_text(json_payload(studio) + "\n")
        (self.delivery / "studio.html").write_text(html_document(studio))
        return seal(self.delivery)

    def test_require_pilot_refuses_initial_admission_and_existing_process_dispatch(
        self,
    ):
        self.fixture()
        options = ["--provider", "local", "--trust-local-adapter", "--require-pilot"]
        code, denied = self.cli("prepare", self.run_dir, self.project, *options)
        self.assertEqual(code, 2)
        self.assertEqual(denied["reason"], "pilot_requirements_unmet")
        self.assertIn("isolated_evaluator", denied["missing"])
        self.assertIn("restricted_provider", denied["missing"])
        self.assertFalse(self.run_dir.exists())
        self.prepare()
        before = (self.run_dir / "autonomy.json").read_bytes()
        code, denied = self.cli("auto", self.run_dir, "--require-pilot")
        self.assertEqual(code, 2)
        self.assertEqual(denied["reason"], "pilot_requirements_unmet")
        self.assertEqual((self.run_dir / "autonomy.json").read_bytes(), before)
        self.assertEqual(self.calls(), [])

    def test_sample_coverage_failed_baseline_cannot_prepare_or_call_provider(self):
        self.fixture(base_count=3)
        with self.assertRaises(ValueError):
            self.prepare()
        self.assertFalse(self.run_dir.exists())
        self.assertEqual(self.calls(), [])

    def test_verified_assurance_checks_design_falsifier_and_independent_sample_rollback(
        self,
    ):
        self.fixture(audit_count=3)
        self.config.update(
            mode="comparison",
            intent="exploration",
            budget={"rounds": 7, "batch": 1, "repeats": 1},
        )
        self.write_project()
        self.prepare()
        result = self.resume()
        verified = verify_delivery(
            self.delivery, expected_sha256=result["sha256sums_sha256"]
        )
        self.assertTrue(verified["passed"], verified["errors"])
        self.assertEqual(verified["version"], 2)
        self.assertEqual(len(self.calls()), 14)
        bundle = read_json(self.delivery / "nodes.json")
        summary = read_json(self.delivery / "summary.json")
        expected_categories = [
            "quality_failed",
            "error",
            "error",
            "invalid",
            "invalid",
            "error",
            "exact",
        ]
        for group in summary["groups"]:
            key = group["id"]
            with self.subTest(group=key):
                self.assertEqual(
                    [row["category"] for row in group["attempts"]], expected_categories
                )
                self.assertEqual(group["lock"]["id"], "c007")
                self.assertEqual(group["acceptance"]["outcome"], "execution_error")
                self.assertTrue(group["acceptance"]["fallback"])
                self.assertEqual(group["acceptance"]["retained"], "original")
                slots = {
                    item["id"]: item
                    for item in bundle["trace"]["slots"]
                    if item["group"] == key
                }
                self.assertEqual(slots["c001"]["checks"]["failed"], [CASE])
                self.assertEqual(slots["c001"]["checks"]["sampleCount"], 4)
                self.assertIsNone(slots["c004"]["design"])
                self.assertIsNone(slots["c005"]["design"])
                self.assertEqual(slots["c007"]["checks"]["observed"], {CASE: 0})
                self.assertEqual(
                    slots["c007"]["design"]["observed_delta"]["total"], -20
                )
                self.assertEqual(
                    slots["c007"]["design"]["falsifier_result"],
                    {
                        "status": "falsified",
                        "observed": -20,
                    },
                )
                self.assertEqual(
                    slots["c007"]["historicalGates"],
                    {
                        "previouslyFailed": 1,
                        "passed": 1,
                        "failed": 0,
                        "unmeasured": 0,
                    },
                )
                gate_hash = fingerprint(["edge", "max", 2])
                self.assertEqual(slots["c001"]["gateOutcomes"], {gate_hash: False})
                self.assertEqual(slots["c007"]["gateOutcomes"], {gate_hash: True})
                self.assertEqual(bundle["frontiers"][key], frontier_archive(group))
                trace = bundle["frontiers"][key]
                self.assertEqual(
                    trace["rounds"][0]["lock_routes"]["cheapest"]["selected"],
                    "original",
                )
                self.assertEqual(
                    trace["final"]["lock_routes"]["exact_preferred"]["selected"], "c007"
                )
        self.assertNotIn("PRIVATE_ASSURANCE_PROPOSAL", str(bundle))
        pin = result["sha256sums_sha256"]
        code, pilot = self.cli(
            "verify", self.delivery, "--expected-sha256", pin, "--require-pilot"
        )
        self.assertEqual(code, 3)
        self.assertTrue(pilot["valid"])
        self.assertIn("engineering_readiness", pilot["pilot"]["missing_conditions"])
        self.assertEqual(
            pilot["pilot"]["failed_acceptance_groups"], ["direct-01", "system-01"]
        )

        changed = deepcopy(bundle)
        final_slot = next(
            item
            for item in changed["trace"]["slots"]
            if item["group"] == "direct-01" and item["id"] == "c007"
        )
        final_slot["gateOutcomes"][fingerprint(["edge", "max", 2])] = False
        modified_pin = self.rewrite_evidence(changed)
        verdict = verify_delivery(self.delivery, expected_sha256=modified_pin)
        self.assertEqual(verdict["errors"][0]["code"], "invalid_node_evidence")

        changed = deepcopy(bundle)
        changed["frontiers"]["system-01"]["rounds"][0]["attempts_seen"] = 7
        modified_pin = self.rewrite_evidence(changed)
        verdict = verify_delivery(self.delivery, expected_sha256=modified_pin)
        self.assertEqual(verdict["errors"][0]["code"], "invalid_node_evidence")

    def test_ready_native_pilot_can_retain_original_and_resume_without_downgrading(
        self,
    ):
        self.fixture()
        self.config.update(
            intent="exploration", budget={"rounds": 1, "batch": 1, "repeats": 1}
        )
        self.write_project()
        for role in ("train", "development", "holdout"):
            (self.path / self.config["assets"][role]).write_text(
                f"independent fixture role {role}"
            )
        adapter = self.path / "adapter.py"
        declared = {
            "version": 1,
            "moduleId": "other",
            "originalFamilyHash": "4" * 64,
            "tier": "real-isp",
            "bitDepth": 10,
            "width": 64,
            "height": 64,
            "resolutionClass": "primary",
            "alignment": 16,
            "dataSplit": "unseen-module",
            "independentHoldout": True,
            "scenes": ["boundary"],
            "holdoutSplits": ["scene"],
        }
        source = (
            adapter.read_text()
            .replace(
                '        "audit_sample_unit":',
                f'        "qualification": {declared!r},\n'
                '        "graph": {"contracts": {"boundary": "replicate", "state": False,\n'
                '                 "rounding": "integer", "saturation": "defined"}},\n'
                '        "audit_sample_unit":',
            )
            .replace(
                '"body": "fixture_original"}',
                '"body": "fixture_original", "inputs": []}',
            )
            .replace(
                "        return self.evaluate(graph or self.baseline()[0]), AUDIT_COUNT",
                "        result = self.evaluate(graph or self.baseline()[0])\n"
                "        result['diagnostics']['sample_set_hash'] = '5' * 64\n"
                "        return result, AUDIT_COUNT",
            )
        )
        adapter.write_text(source)
        dispatches = []

        def propose(request):
            dispatches.append(request["context"]["round"])
            self.assertIn("design", request["response_schema"]["candidate"]["required"])
            self.assertNotIn("assurance", request["context"]["objective"])
            return {
                "candidates": [
                    {
                        "parent": "original",
                        "hypothesis": "Fixture preserves original samples",
                        "graph": request["context"]["baseline"]["graph"],
                        "design": {
                            "version": 1,
                            "structure_family": "other",
                            "affected_paths": [["fixture"]],
                            "expected_delta": {
                                "logic": 0,
                                "memory": 0,
                                "traffic": 0,
                                "total": 0,
                            },
                            "preserved_invariants": ["interface"],
                            "falsifier": {
                                "metric": "exact",
                                "op": "eq",
                                "threshold": 0,
                            },
                        },
                    }
                ]
            }

        identity = {"kind": "openai-compatible", "fingerprint": "2" * 64}
        with patch(
            "ispopt.workflow.autonomous._provider",
            return_value=(SimpleNamespace(propose=propose), identity),
        ):
            code, prepared = self.cli(
                "prepare",
                self.run_dir,
                self.project,
                "--provider",
                "openai-compatible",
                "--trust-local-adapter",
                "--isolation",
                "sandbox",
                "--require-pilot",
            )
            if prepared.get("reason") == "sandbox_unavailable" and not os.environ.get(
                "ISPOPT_TEST_REQUIRE_SANDBOX"
            ):
                self.skipTest("native policy unavailable on this test host")
            self.assertEqual(code, 0, prepared)
            self.assertEqual(prepared["executionPolicy"]["mode"], "sandbox")
            self.assertEqual(dispatches, [])
            with self.assertRaisesRegex(Blocked, "execution_policy_changed"):
                execute(self.run_dir, None, None, False, isolation="process")
            result = self.resume()
            self.assertEqual(dispatches, [1])
            pin = result["sha256sums_sha256"]
            code, verdict = self.cli(
                "verify", self.delivery, "--expected-sha256", pin, "--require-pilot"
            )
            self.assertEqual(code, 0, verdict)
            self.assertTrue(verdict["pilot"]["ready"])
            self.assertEqual(verdict["groups"][0]["retained"], "original")
            self.assertFalse(verdict["improved"])
            code, unpinned = self.cli("verify", self.delivery, "--require-pilot")
            self.assertEqual(code, 3)
            self.assertEqual(
                unpinned["pilot"]["missing_conditions"], ["trusted_digest"]
            )
            resumed = execute(self.run_dir, None, None, False, require_pilot=True)
            self.assertEqual(resumed["sha256sums_sha256"], pin)
            self.assertEqual(dispatches, [1])

    def test_cached_mixed_batch_keeps_required_design_and_valid_sibling(self):
        self.fixture(queue=True)
        self.config["budget"] = {"rounds": 1, "batch": 2, "repeats": 1}
        self.write_project()
        self.prepare()
        with patch.object(Engine, "_reserve", side_effect=KeyboardInterrupt):
            with self.assertRaisesRegex(Blocked, "interrupted"):
                self.resume()
        self.assertEqual(len(self.calls()), 1)
        result = self.resume()
        verified = verify_delivery(
            self.delivery, expected_sha256=result["sha256sums_sha256"]
        )
        self.assertTrue(verified["passed"], verified["errors"])
        self.assertEqual(len(self.calls()), 1)
        group = read_json(self.delivery / "summary.json")["groups"][0]
        self.assertEqual(
            [row["category"] for row in group["attempts"]], ["invalid", "exact"]
        )
        published = read_json(self.delivery / "nodes.json")["trace"]["slots"]
        self.assertIsNone(published[0]["design"])
        self.assertEqual(published[1]["design"]["observed_delta"]["total"], -20)


if __name__ == "__main__":
    unittest.main()
