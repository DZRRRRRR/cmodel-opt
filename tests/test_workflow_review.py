from copy import deepcopy
from hashlib import sha256
import tempfile
from pathlib import Path
import unittest

from ispopt.workflow import review
from ispopt.studio.data import workflow_case


def example(mode="single"):
    return {
        "mode": mode,
        "intent": "smoke",
        "adapter": "local",
        "phase": "audited",
        "budget": {"rounds": 2, "batch": 2, "repeats": 1},
        "selection": "cheapest",
        "protocol_hash": "b" * 64,
    }


def group(arm="single", retained=75):
    secret = "/private/test/provider-key"
    e = {
        "passes": True,
        "exact": True,
        "cost": 75,
        "error": {"mae": 0, "p99": 0, "max": 0, "payload": secret},
        "diagnostics": {
            "resource_components": {"logic": 25, "memory": 50, "path": secret},
            "counterexamples": [{"patch": secret}],
        },
    }
    return {
        "id": f"{arm}-01",
        "arm": arm,
        "repeat": 1,
        "strategy": "direct" if arm == "direct" else "released",
        "report": {
            "baseline_cost": 100,
            "completed_rounds": 2,
            "attempts": [
                {
                    "id": "c001",
                    "round": 1,
                    "slot": 1,
                    "category": "exact",
                    "hypothesis": secret,
                    "graph": secret,
                    "evaluation": e,
                },
                {
                    "id": "c002",
                    "round": 1,
                    "slot": 2,
                    "category": "error",
                    "reason": secret,
                    "failure_guidance": {
                        "code": "line_consumer_count",
                        "advice": secret,
                    },
                },
                {
                    "id": "c003",
                    "round": 2,
                    "slot": 1,
                    "category": "bounded",
                    "evaluation": {**e, "cost": 110, "exact": False},
                },
                {"id": "c004", "round": 2, "slot": 2, "category": "duplicate"},
            ],
            "locked": {"id": "c001", "cost": 75, "hash": "a" * 64},
            "audit": {
                "status": "complete",
                "retained": "c001" if retained < 100 else "original",
                "retained_cost": retained,
                "decimal_seed": secret,
                "frame_pairs": 80,
                "seed_commitment": "c" * 64,
                "evaluation": e,
            },
            "objective": {"path": secret},
        },
    }


class ReviewTests(unittest.TestCase):
    def test_matching_sample_set_is_required_when_either_arm_records_it(self):
        same = "1" * 64
        cases = (
            (None, None, True),
            (same, same, True),
            (same, "2" * 64, False),
            (same, None, False),
            (None, same, False),
        )
        for direct_hash, system_hash, paired in cases:
            with self.subTest(direct=direct_hash, system=system_hash):
                direct, system = group("direct"), group("system")
                for arm, value in ((direct, direct_hash), (system, system_hash)):
                    if value is not None:
                        arm["report"]["audit"]["evaluation"]["diagnostics"][
                            "sample_set_hash"
                        ] = value
                summary = review.summarize(example("comparison"), [direct, system])
                comparison = summary["comparison"]
                self.assertIs(comparison["complete"], paired)
                self.assertEqual(len(comparison["pairs"]), int(paired))
                self.assertEqual(
                    comparison["unpaired"],
                    []
                    if paired
                    else [{"repeat": 1, "reason_code": "sample_set_mismatch"}],
                )
                for arm, value in zip(summary["groups"], (direct_hash, system_hash)):
                    if value is None:
                        self.assertNotIn("sample_set_hash", arm["acceptance"])
                    else:
                        self.assertEqual(arm["acceptance"]["sample_set_hash"], value)

    def test_missing_or_malformed_legacy_audit_evaluation_has_no_sample_set(self):
        for evaluation in (None, [], {"diagnostics": "malformed"}, {"diagnostics": {}}):
            with self.subTest(evaluation=evaluation):
                entry = group()
                entry["report"]["audit"]["evaluation"] = evaluation
                acceptance = review.summarize(example(), [entry])["groups"][0][
                    "acceptance"
                ]
                self.assertNotIn("sample_set_hash", acceptance)
                self.assertNotEqual(acceptance["outcome"], "passed")

    def test_public_report_and_studio_require_same_acceptance_evidence(self):
        positive = {"mae": 0.25, "p99": 1, "max": 2}
        cases = (
            (80, {"exact": False, "error": positive}, "passed", None),
            (
                None,
                {"exact": False, "error": positive},
                "unverified",
                "incomplete_evidence",
            ),
            (
                0,
                {"exact": False, "error": positive},
                "unverified",
                "incomplete_evidence",
            ),
            (
                "80",
                {"exact": False, "error": positive},
                "unverified",
                "incomplete_evidence",
            ),
            (
                True,
                {"exact": False, "error": positive},
                "unverified",
                "incomplete_evidence",
            ),
            (80, {"exact": True, "error": positive}, "failed", "inconsistent_exact"),
            (
                80,
                {"exact": False, "error": {"mae": 0}},
                "unverified",
                "incomplete_evidence",
            ),
            (
                80,
                {"exact": None, "error": positive},
                "unverified",
                "incomplete_evidence",
            ),
        )
        for samples, updates, expected, reason in cases:
            with self.subTest(samples=samples, updates=updates):
                entry = group()
                report = entry["report"]
                raw = report["audit"]
                raw["locked"] = report["locked"]
                raw["evaluation"] = {**raw["evaluation"], **updates}
                raw["frame_pairs"] = samples
                acceptance = review.summarize(example(), [entry])["groups"][0][
                    "acceptance"
                ]
                root = Path("fixture")
                records = {
                    root / "experiment.json": {
                        "phase": "audited",
                        "groups": [{"id": "single-01"}],
                    },
                    root / "groups/single-01/state.json": {
                        "baseline": {"evaluation": {"cost": 100}},
                        "locked": report["locked"],
                    },
                    root / "groups/single-01/audit.json": raw,
                }
                audit = workflow_case(
                    root, 1, read=records.__getitem__, autonomy_record=None
                )["groups"][0]["audit"]
                self.assertEqual(
                    (acceptance["outcome"], acceptance["reason_code"]),
                    (expected, reason),
                )
                self.assertEqual(
                    (audit["outcome"], audit["reasonCode"]), (expected, reason)
                )
                self.assertEqual(audit["retainedCost"], acceptance["cost"])
                self.assertEqual(audit["pairs"], acceptance["sample_count"])

    def test_acceptance_sample_unit_varies_by_task(self):
        entry = group()
        report = entry["report"]
        report["objective"]["audit_sample_unit"] = "samples"
        report["audit"]["frame_pairs"] = 256
        summary = review.summarize(example(), [entry])
        acceptance = summary["groups"][0]["acceptance"]
        self.assertEqual(acceptance["sample_count"], 256)
        self.assertEqual(acceptance["sample_unit"], "samples")
        self.assertNotIn("frame_pairs", acceptance)
        self.assertIn("256 samples", review.markdown(summary))
        self.assertIn(
            "Locked resource components on acceptance logic 25, memory 50",
            review.markdown(summary),
        )
        report["task"] = "matf-arch"
        report["objective"].pop("audit_sample_unit")
        summary = review.summarize(example(), [entry])
        self.assertEqual(summary["groups"][0]["acceptance"]["frame_pairs"], 256)
        self.assertIn("256 frame pairs", review.markdown(summary))

    def test_export_sanitizes_process_and_protects_existing_directory(self):
        summary = review.summarize(example(), [group()])
        row = summary["groups"][0]
        self.assertEqual((row["passed_quality"], row["eligible"]), (2, 1))
        self.assertEqual(row["rounds"][1]["incumbent"], {"id": "c001", "cost": 75})
        self.assertEqual(row["zero_error_best"], {"id": "c001", "cost": 75})
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "export"
            review.export(summary, target)
            self.assertEqual(
                sorted(p.name for p in target.iterdir()),
                ["SHA256SUMS", "report.md", "summary.json"],
            )
            for file in target.iterdir():
                for forbidden in (
                    "/private",
                    "provider-key",
                    "decimal_seed",
                    "counterexamples",
                    "hypothesis",
                ):
                    self.assertNotIn(forbidden, file.read_text())
            for row in (target / "SHA256SUMS").read_text().splitlines():
                digest, filename = row.split("  ")
                self.assertEqual(
                    digest, sha256((target / filename).read_bytes()).hexdigest()
                )
            with self.assertRaises(FileExistsError):
                review.export(summary, target)
            raw = deepcopy(summary)
            raw["graph"] = "private"
            with self.assertRaises(ValueError):
                review.export(raw, Path(directory) / "unexpected")

    def test_comparison_uses_retained_result_and_pending_is_explicit(self):
        d, s = group("direct", 100), group("system")
        summary = review.summarize(example("comparison"), [d, s])
        pair = summary["comparison"]["pairs"][0]
        self.assertEqual(pair["winner"], "system")
        self.assertEqual(pair["delta_pp"], 25)
        self.assertTrue(summary["groups"][0]["acceptance"]["fallback"])
        self.assertIsNone(summary["comparison"]["relative_saving_pct"])
        del s["report"]["audit"]
        summary = review.summarize(example("comparison"), [d, s])
        self.assertFalse(summary["comparison"]["complete"])
        self.assertEqual(summary["comparison"]["pairs"], [])

    def test_original_cost_conflict_is_not_a_successful_audit(self):
        entry = group(retained=100)
        report = entry["report"]
        report["locked"] = {**report["locked"], "id": "original", "cost": 100}
        audit = report["audit"]
        audit["evaluation"] = {**audit["evaluation"], "cost": 101}
        audit["reason"] = "locked and audit costs differ"
        summary = review.summarize(example(), [entry])
        acceptance = summary["groups"][0]["acceptance"]
        self.assertEqual(acceptance["status"], "complete")
        self.assertEqual(acceptance["outcome"], "failed")
        self.assertEqual(acceptance["reason_code"], "cost_mismatch")
        self.assertEqual(acceptance["retained"], "original")
        self.assertFalse(acceptance["fallback"])
        self.assertIsNone(acceptance["saving_pct"])
        markdown = review.markdown(summary)
        self.assertIn("Independent cost differs from the frozen cost.", markdown)
        self.assertIn("Effective savings unavailable.", markdown)
        self.assertNotIn("locked and audit costs differ", markdown)

        audit["evaluation"]["cost"] = 100
        audit["reason"] = "ok"
        acceptance = review.summarize(example(), [entry])["groups"][0]["acceptance"]
        self.assertEqual(acceptance["outcome"], "passed")
        self.assertEqual(acceptance["saving_pct"], 0)

    def test_acceptance_status_reason_codes_and_trusted_pair_dispositions(self):
        cases = (
            (
                "failed",
                "private exception",
                {},
                False,
                "execution_error",
                "audit_execution_failed",
                True,
            ),
            ("interrupted", None, {}, False, "interrupted", "audit_interrupted", True),
            (
                "complete",
                None,
                {"passes": False, "cost": 75},
                False,
                "failed",
                "quality_failed",
                True,
            ),
            (
                "complete",
                None,
                {"passes": True, "exact": False, "cost": 75},
                True,
                "failed",
                "exact_required",
                True,
            ),
            (
                "complete",
                None,
                {"passes": True, "cost": 75},
                True,
                "unverified",
                "incomplete_evidence",
                False,
            ),
            (
                "complete",
                None,
                {"passes": True, "cost": 76},
                False,
                "failed",
                "cost_mismatch",
                False,
            ),
        )
        for status, reason, evaluated, exact, expected, code, rollback in cases:
            with self.subTest(code=code):
                direct, system = (
                    group("direct", 100 if rollback else 75),
                    group("system"),
                )
                report = direct["report"]
                report["locked"]["require_exact"] = exact
                audit = report["audit"]
                audit.update(
                    status=status, reason=reason, evaluation=evaluated, frame_pairs=None
                )
                summary = review.summarize(example("comparison"), [direct, system])
                outcome = summary["groups"][0]["acceptance"]
                self.assertEqual(
                    (outcome["outcome"], outcome["reason_code"]), (expected, code)
                )
                self.assertEqual(outcome["saving_pct"], 0 if rollback else None)
                self.assertIsNone(outcome["sample_count"])
                self.assertEqual(
                    bool(summary["comparison"]["pairs"]),
                    rollback and status in ("failed", "interrupted"),
                )
                self.assertNotIn("private exception", review.markdown(summary))
                review.check_export(summary)

    def test_pair_checks_holdout_commitment_unit_count_and_baseline(self):
        cases = (
            ("commitment_missing", {"seed_commitment": "private-invalid"}, {}, {}),
            ("commitment_mismatch", {"seed_commitment": "d" * 64}, {}, {}),
            ("sample_unit_mismatch", {}, {"audit_sample_unit": "frame_pairs"}, {}),
            ("sample_count_mismatch", {"frame_pairs": 81}, {}, {}),
            ("sample_count_missing", {"frame_pairs": 0}, {}, {}),
            ("baseline_mismatch", {}, {}, {"baseline_cost": 101}),
            ("baseline_missing", {}, {}, {"baseline_cost": 0}),
        )
        for reason, audit, objective, report in cases:
            with self.subTest(reason=reason):
                direct, system = group("direct"), group("system")
                direct["report"]["audit"].update(audit)
                direct["report"]["objective"].update(objective)
                direct["report"].update(report)
                summary = review.summarize(example("comparison"), [direct, system])
                pair = summary["comparison"]
                self.assertFalse(pair["complete"])
                self.assertEqual(pair["pairs"], [])
                self.assertEqual(
                    pair["unpaired"], [{"repeat": 1, "reason_code": reason}]
                )
                self.assertNotIn("delta_pp", pair)
                report_text = review.markdown(summary)
                self.assertIn(review.PAIR_REASON_TEXT[reason], report_text)
                self.assertNotIn("private-invalid", report_text)
                review.check_export(summary)

    def test_pair_records_execution_and_interruption_fallback_without_sample_counts(
        self,
    ):
        for status, reason in (
            ("failed", "audit_execution_failed"),
            ("interrupted", "audit_interrupted"),
        ):
            with self.subTest(status=status):
                direct, system = group("direct", 100), group("system")
                direct["report"]["audit"].update(
                    status=status, frame_pairs=None, evaluation=None
                )
                summary = review.summarize(example("comparison"), [direct, system])
                paired = summary["comparison"]
                self.assertTrue(paired["complete"])
                self.assertEqual(paired["unpaired"], [])
                (pair,) = paired["pairs"]
                self.assertEqual(pair["fallback_sources"], {"direct": reason})
                self.assertEqual(pair["direct_saving_pct"], 0)
                self.assertIsNone(summary["groups"][0]["acceptance"]["sample_count"])
                self.assertIn("Sample count unavailable.", review.markdown(summary))
                review.check_export(summary)
