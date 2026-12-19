"""Verify the offline promotion gate independently of models and evaluators."""

from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from ispopt.workflow.assurance import development_checks, readiness
from ispopt.workflow.promotion import promote, qualification_profile
from ispopt.workflow.semantics import semantic_profile


def token(text):
    return sha256(text.encode()).hexdigest()


PROVIDER = token("provider")
CANDIDATE = token("candidate")
FALLBACK = token("fallback")
SCENES = [
    "flat",
    "texture",
    "edge",
    "low_light",
    "noise",
    "motion",
    "scene_cut",
    "boundary",
    "extreme",
]


def profile(module, bit=10, width=1920, height=1088, resolution="primary"):
    return {
        "version": 1,
        "moduleId": module,
        "originalFamilyHash": token(module),
        "tier": "real-isp",
        "bitDepth": bit,
        "width": width,
        "height": height,
        "resolutionClass": resolution,
        "alignment": 16,
        "dataSplit": "unseen-module",
        "independentHoldout": True,
        "scenes": SCENES,
        "holdoutSplits": ["scene", "device", "version", "time"],
    }


def task_card(declared, strategy, mode):
    case = token("fixture-regression")
    controls = {
        "version": 1,
        "developmentSamples": 8,
        "holdoutSamples": 12,
        "sampleUnit": "samples",
        "requireDesign": True,
        "regressions": [{"caseHash": case, "metric": "max", "limit": 1}],
        "maxRelativeCostUncertainty": 0.2,
    }
    reading = {
        "diagnostics": {
            "development_sample_count": 8,
            "regressions": {case: 0},
            "cost_uncertainty": {"method": "sensitivity", "relative": 0.05},
            "resource_components": {"logic": 25, "memory": 75},
        }
    }
    graph = {"output": "point", "nodes": [{"id": "point", "body": "return p[0];"}]}
    objective = {
        "graph": {
            "entry": "candidate(p, t)",
            "contracts": {
                "boundary": "point domain",
                "state": False,
                "rounding": "integer truncation",
                "saturation": "in range",
            },
        },
        "cost_model": {
            "unit": "weighted_llvm_ir_proxy",
            "width": declared["width"],
            "height": declared["height"],
        },
    }
    return {
        "intent": "exploration",
        "identity": {
            "strategyHash": strategy,
            "baselineHash": token(declared["moduleId"] + "-normalized"),
            "sources": {
                **{key: token(key) for key in ("train", "development", "holdout")},
                "original": token(declared["moduleId"] + "-original"),
            },
        },
        "provider": {"kind": "openai-compatible", "fingerprint": PROVIDER},
        "executionPolicy": {"mode": mode, "timeoutSeconds": 30},
        "qualification": declared,
        "assurance": controls,
        "baselineChecks": development_checks(reading, controls),
        "quality": {"thresholds": {"mae": 1, "p99": 1, "max": 1}},
        "semantics": semantic_profile(graph, objective, reading),
    }


class PromotionTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.matrix = self.directory / "promotion.json"
        self.data = {
            "version": 1,
            "candidate": {
                "strategyHash": CANDIDATE,
                "providerFingerprint": PROVIDER,
                "deliveries": [],
            },
            "fallback": {
                "strategyHash": FALLBACK,
                "providerFingerprint": PROVIDER,
                "deliveries": [],
            },
        }
        self.files = {}

    def write_ref(self, role, declared, number, **option):
        idx = len(self.files)
        reference = f"delivery-{idx}"
        pin = token(reference)
        self.data[role]["deliveries"].append({"path": reference, "sha256": pin})
        commitment = option.get("commitment", token(reference + "-holdout"))
        sample_set = option.get("sample_set", token(reference + "-sample-set"))
        delta = option.get("delta", 10)
        card = task_card(
            declared, self.data[role]["strategyHash"], option.get("mode", "sandbox")
        )
        data = {
            "task-card.json": card,
            "delivery.json": {
                "version": 2,
                "id": token(reference + "-id")[:48],
                "protocolHash": token(json.dumps(declared, sort_keys=True) + role),
            },
            "summary.json": {"groups": [], "comparison": {"pairs": []}},
            "nodes.json": {
                "trace": {"slots": [], "calls": [], "audit": []},
                "readiness": readiness(card),
            },
        }
        for repeat in range(1, option.get("paired_repeats", 1) + 1):
            for arm in ("direct", "system"):
                group = f"{arm}-{repeat:02d}"
                failed = arm == "system" and option.get("failed")
                error = float(
                    bool(arm == "system" and option.get("quality_regression"))
                )
                row = {
                    "id": group,
                    "repeat": repeat,
                    "arm": arm,
                    "completed_rounds": 1,
                    "attempted": 2,
                    "outcomes": {"error": 1} if failed else {},
                    "acceptance": {
                        "outcome": "passed",
                        "saving_pct": 20 + (delta if arm == "system" else 0),
                        "seed_commitment": commitment,
                        "evaluation": {
                            "passes": True,
                            "exact": not error
                            and not (arm == "system" and option.get("bounded_system")),
                            "error": {"mae": error, "p99": error, "max": error},
                        },
                    },
                }
                data["summary.json"]["groups"].append(row)
                trace = data["nodes.json"]["trace"]
                collapse = arm == "system" and option.get("diversity_regression")
                for slot in range(2):
                    identifier = f"c{slot + 1:03}"
                    recovered = arm == "system" and option.get("recovered_worker_error")
                    trace["slots"].append(
                        {
                            "group": group,
                            "id": identifier,
                            "graphHash": token(reference + identifier),
                            "structureHash": token(f"struct-{0 if collapse else slot}"),
                            "steps": [
                                *([{"outcome": "infra_error"}] if recovered else []),
                                {"outcome": "completed"},
                            ],
                        }
                    )
                trace["calls"].append({"group": group, "disposition": "received"})
                trace["audit"].append({"group": group, "sampleSetHash": sample_set})
            data["summary.json"]["comparison"]["pairs"].append(
                {"repeat": repeat, "delta_pp": delta}
            )
        self.files[reference] = {
            "pin": pin,
            "data": data,
            "version": option.get("version", 2),
            "number": number,
        }
        return data

    def complete(self, role, *, crossed=True, **option):
        for module in ("denoise", "sharpen"):
            sizes = [
                (1280, 720, "primary"),
                (1920, 1088, "primary"),
                (1919, 1081, "unaligned"),
            ]
            points = (
                [(bit, *size) for bit in (8, 10) for size in sizes]
                if crossed
                else [(bit, *size) for bit, size in zip((8, 10, 10), sizes)]
            )
            for bit, width, height, category in points:
                for number in range(2):
                    self.write_ref(
                        role,
                        profile(module, bit, width, height, category),
                        number,
                        **option,
                    )

    def fake_verify(self, path, *, expected_sha256):
        source = self.files[path.name]
        if expected_sha256 != source["pin"]:
            return {"passed": False}
        return {
            "passed": True,
            "version": source["version"],
            "trust": "external_digest_match",
            "intent": "exploration",
            "comparison": "complete",
        }

    def fake_read(self, path, expected):
        item = self.files[path.name]
        self.assertEqual(expected, item["pin"])
        return {
            key: json.dumps(value).encode() for key, value in item["data"].items()
        }, expected

    def evaluate(self):
        self.matrix.write_text(json.dumps(self.data))
        with (
            patch(
                "ispopt.workflow.promotion.verify_delivery",
                side_effect=self.fake_verify,
            ) as verify,
            patch("ispopt.workflow.promotion._read_bundle", side_effect=self.fake_read),
        ):
            report = promote(self.matrix)
        return report, verify.call_count

    def test_promotes_and_clusters_shared_holdout_pairs_by_delivery(self):
        self.complete("candidate", paired_repeats=3)
        self.complete("fallback", delta=5, paired_repeats=3)
        report, calls = self.evaluate()
        self.assertEqual(calls, 48)
        self.assertEqual(report["decision"], "promote")
        self.assertEqual(report["selected"]["strategyHash"], CANDIDATE)
        self.assertEqual(report["candidate"]["statistics"]["count"], 24)
        self.assertEqual(report["candidate"]["statistics"]["ci95_pp"], [10, 10])
        self.assertEqual(report["candidate"]["statistics"]["variance_pp2"], 0)
        self.assertEqual(report["candidate"]["worst_module"]["mean_pp"], 10)

    def test_blocks_when_either_original_identity_is_reused_across_families(self):
        self.data["version"] = 2
        self.complete("candidate", delta=12)
        self.complete("fallback", delta=6)
        self.assertEqual(self.evaluate()[0]["decision"], "promote")
        unchanged = deepcopy(self.files)
        for duplicate in ("original", "baselineHash"):
            with self.subTest(duplicate=duplicate):
                self.files = deepcopy(unchanged)
                for row in self.files.values():
                    identity = row["data"]["task-card.json"]["identity"]
                    fields = (
                        identity["sources"] if duplicate == "original" else identity
                    )
                    fields[duplicate] = token("one-source")
                report, _ = self.evaluate()
                self.assertEqual(report["decision"], "blocked")
                for role in ("candidate", "fallback"):
                    self.assertIn(
                        "cross_family_original_or_baseline_reuse", report[role]["gaps"]
                    )

    def test_blocks_without_verified_fallback(self):
        self.complete("candidate")
        report, _ = self.evaluate()
        self.assertTrue(report["candidate"]["qualified"])
        self.assertIn("requires_two_unseen_real_modules", report["fallback"]["gaps"])
        self.assertEqual(report["decision"], "blocked")
        self.assertIsNone(report["selected"])

    def test_each_delivery_with_incomplete_readiness_blocks_otherwise_qualified_candidate(
        self,
    ):
        self.complete("candidate")
        self.complete("fallback")
        delivery = next(iter(self.files.values()))["data"]
        card = delivery["task-card.json"]
        self.assertTrue(delivery["nodes.json"]["readiness"]["ready"])
        card["baselineChecks"] = None
        delivery["nodes.json"]["readiness"] = readiness(card)
        report, _ = self.evaluate()
        self.assertEqual(report["decision"], "rollback")
        self.assertEqual(report["selected"]["strategyHash"], FALLBACK)
        self.assertTrue(
            any(
                "requires_engineering_readiness" in module["gaps"]
                for module in report["candidate"]["modules"]
            )
        )

    def test_rolls_back_with_quality_failure_tool_errors_or_lost_diversity(self):
        self.complete(
            "candidate",
            quality_regression=True,
            failed=True,
            diversity_regression=True,
            recovered_worker_error=True,
        )
        self.complete("fallback")
        report, _ = self.evaluate()
        self.assertEqual(report["decision"], "rollback")
        self.assertEqual(report["selected"]["strategyHash"], FALLBACK)
        for module in report["candidate"]["modules"]:
            self.assertTrue(
                {
                    "independent_quality_regression_or_unknown",
                    "evaluator_failure_rate_regression",
                    "structure_diversity_regression",
                    "structure_diversity_evidence_insufficient",
                    "worker_infra_failure_rate_regression",
                }
                <= set(module["gaps"])
            )

    def test_holdout_duplicates_and_old_or_unpinned_delivery_do_not_supply_evidence(
        self,
    ):
        declared = profile("denoise")
        commitment = token("same independent holdout")
        self.write_ref("candidate", declared, 0, commitment=commitment)
        self.write_ref("candidate", declared, 1, commitment=commitment)
        self.write_ref("candidate", declared, 2, version=1)
        self.write_ref("candidate", declared, 3)
        self.data["candidate"]["deliveries"][-1]["sha256"] = token("fake manifest")
        report, _ = self.evaluate()
        candidate = report["candidate"]
        self.assertEqual(candidate["verified_deliveries"], 1)
        self.assertEqual(
            [item["reason"] for item in candidate["invalid_evidence"]],
            [
                "reused_delivery_or_holdout",
                "requires_v2_complete_exploration_comparison",
                "delivery_verification_failed",
            ],
        )
        self.assertIn(
            "workpoint_independent_repeats_insufficient",
            candidate["modules"][0]["gaps"],
        )

    def test_distinct_seeds_cannot_substitute_for_a_distinct_sample_set(self):
        shared = token("same measured sample set")
        declared = profile("denoise")
        first = self.write_ref("candidate", declared, 0, sample_set=shared)
        second = self.write_ref("candidate", declared, 1, sample_set=shared)
        self.assertNotEqual(
            first["summary.json"]["groups"][0]["acceptance"]["seed_commitment"],
            second["summary.json"]["groups"][0]["acceptance"]["seed_commitment"],
        )
        report, _ = self.evaluate()
        self.assertEqual(report["candidate"]["verified_deliveries"], 1)
        self.assertEqual(
            report["candidate"]["invalid_evidence"][0]["reason"],
            "reused_holdout_sample_set",
        )
        self.assertIn(
            "workpoint_independent_repeats_insufficient",
            report["candidate"]["modules"][0]["gaps"],
        )

    def test_each_workpoint_needs_matching_valid_sample_hashes_for_all_groups(self):
        self.complete("candidate")
        self.complete("fallback")
        audit = next(iter(self.files.values()))["data"]["nodes.json"]["trace"]["audit"]
        original = dict(audit[0])
        for modification in (
            {},
            {"sampleSetHash": original["sampleSetHash"].upper()},
            {"sampleSetHash": token("different group values")},
        ):
            with self.subTest(modification=modification):
                audit[0] = {"group": original["group"], **modification}
                report, _ = self.evaluate()
                self.assertEqual(report["decision"], "rollback")
                gaps = {
                    issue
                    for module in report["candidate"]["modules"]
                    for issue in module["gaps"]
                }
                self.assertIn("requires_independent_holdout_sample_set", gaps)
                self.assertIn("workpoint_independent_repeats_insufficient", gaps)

    def test_cannot_downgrade_exact_acceptance_even_with_zero_reported_error(self):
        self.complete("candidate", bounded_system=True)
        self.complete("fallback")
        report, _ = self.evaluate()
        self.assertEqual(report["decision"], "rollback")
        self.assertTrue(
            all(
                "independent_quality_regression_or_unknown" in module["gaps"]
                for module in report["candidate"]["modules"]
            )
        )

    def test_workpoint_requires_a_proxy_sourced_consistent_raster(self):
        self.complete("candidate")
        self.complete("fallback", delta=5)
        card = next(iter(self.files.values()))["data"]["task-card.json"]
        raster = card["semantics"]["resolution"]
        original = dict(raster)
        for modification in (
            {"basis": "qualification_declaration"},
            {"conflict": True},
            {"width": original["width"] + 1},
        ):
            with self.subTest(modification=modification):
                card["semantics"]["resolution"] = {**original, **modification}
                report, _ = self.evaluate()
                self.assertEqual(report["decision"], "rollback")
                self.assertTrue(
                    any(
                        "workpoint_disagrees_with_frozen_task" in module["gaps"]
                        for module in report["candidate"]["modules"]
                    )
                )
        card["semantics"]["resolution"] = {**original, "basis": "proxy_measurement"}
        self.assertEqual(self.evaluate()[0]["decision"], "promote")

    def test_module_coverage_requires_sandbox_true_holdout_and_frozen_raster(self):
        data = self.write_ref("candidate", profile("sharpen"), 0, mode="trusted-local")
        card = data["task-card.json"]
        card["resourceResolution"] = {"width": 640, "height": 480}
        card["qualification"] = {
            **card["qualification"],
            "scenes": [],
            "holdoutSplits": [],
            "tier": "fixture",
            "independentHoldout": False,
        }
        report, _ = self.evaluate()
        gaps = report["candidate"]["modules"][0]["gaps"]
        self.assertTrue(
            {
                "requires_sandbox_execution",
                "requires_independent_holdout_identity",
                "workpoint_disagrees_with_frozen_task",
                "requires_unseen_real_module",
                "requires_two_bit_depths",
                "requires_two_primary_resolutions",
                "requires_distinct_unaligned_resolution",
                "scenario_coverage_incomplete",
                "holdout_split_coverage_incomplete",
            }
            <= set(gaps)
        )

    def test_distinct_family_hashes_do_not_replace_module_and_crossed_workpoint_coverage(
        self,
    ):
        self.complete("candidate", crossed=False)
        for item in self.files.values():
            declared = item["data"]["task-card.json"]["qualification"]
            declared["moduleId"] = "denoise"
        report, _ = self.evaluate()
        candidate = report["candidate"]
        self.assertIn("requires_two_unseen_real_modules", candidate["gaps"])
        self.assertEqual(len(candidate["modules"]), 2)
        for module in candidate["modules"]:
            self.assertIn("bit_depth_resolution_cross_incomplete", module["gaps"])

    def test_confidence_and_matrix_requirements_are_enforced(self):
        self.complete("candidate", delta=1)
        for index, item in enumerate(self.files.values()):
            item["data"]["summary.json"]["comparison"]["pairs"][0]["delta_pp"] = (
                20 if index % 2 else -18
            )
        report, _ = self.evaluate()
        self.assertEqual(report["candidate"]["statistics"]["mean_pp"], 1)
        self.assertIn(
            "pooled_lower_confidence_bound_not_positive", report["candidate"]["gaps"]
        )
        self.data["candidate"]["deliveries"][0]["asserted_gain"] = 100
        with self.assertRaisesRegex(ValueError, "externally trusted"):
            self.evaluate()

    def test_project_profile_projection_rejects_raw_text_and_bad_alignment(self):
        declared = profile("denoise")
        self.assertEqual(
            qualification_profile({"qualification": declared})["scenes"], sorted(SCENES)
        )
        for invalid in (
            {**declared, "private_path": "/not/public"},
            {**declared, "moduleId": "PRIVATE-module"},
            {**declared, "resolutionClass": "unaligned"},
            {**declared, "scenes": ["motion", "motion"]},
        ):
            self.assertIsNone(
                qualification_profile({"qualification": deepcopy(invalid)})
            )


if __name__ == "__main__":
    unittest.main()
