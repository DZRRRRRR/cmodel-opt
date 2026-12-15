"""Offline delivery verification with fabricated measurements and no evaluator calls."""

from contextlib import redirect_stdout
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from ispopt.studio.__main__ import html_document, json_payload
from ispopt.studio.data import Names, _autonomy_card, _dataset, _workflow_audit
from ispopt.workflow.assurance import check_public, development_checks
from ispopt.workflow.autonomous import _card_markdown
from ispopt.workflow.review import markdown, summarize
from ispopt.workflow.semantics import semantic_profile
from ispopt.workflow.verification import main, verify_delivery


def _encode(value):
    return (json.dumps(value, ensure_ascii=False, allow_nan=False) + "\n").encode()


class DeliveryVerificationTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.delivery = Path(temporary.name)

    def _seal(self):
        names = sorted(
            path.name for path in self.delivery.iterdir() if path.name != "SHA256SUMS"
        )
        sums = "".join(
            f"{sha256((self.delivery / name).read_bytes()).hexdigest()}  {name}\n"
            for name in names
        ).encode()
        (self.delivery / "SHA256SUMS").write_bytes(sums)
        return sha256(sums).hexdigest()

    def _fixture(
        self,
        *,
        mode="single",
        intent="exploration",
        dispositions=("passed",),
        matching_commitments=True,
        version=1,
    ):
        budget = {"rounds": 1, "batch": 1, "repeats": 1}
        protocol = "a" * 64
        identified = {
            "version": version,
            "id": "b" * 48,
            "protocolHash": protocol,
            **({"runtimeHash": "f" * 64} if version == 2 else {}),
        }
        card = {
            "version": 1,
            "protocolHash": protocol,
            "mode": mode,
            "intent": intent,
            "selection": "exact-preferred",
            "provider": {"kind": "local", "fingerprint": "c" * 64},
            "budget": {**budget, "totalSlots": len(dispositions)},
            "groups": [],
            "quality": {
                "thresholds": {"mae": 1, "p99": 2, "max": 3},
                "numericRules": [
                    {"key": key, "direction": "max", "value": value}
                    for key, value in (("mae", 1), ("max", 3), ("p99", 2))
                ],
            },
            "costUnit": "weighted_llvm_ir_proxy",
            "iq": {},
            "candidateScope": "adapter-native-graph",
            "interface": None,
            "assets": {"iq": "d" * 64, "quality": "e" * 64},
            "boundaries": {
                "modelMayReceiveCandidateSource": True,
                "development": "development-evidence",
                "holdout": "never-sent",
            },
            "rules": {
                "providerAttemptsPerRound": 3,
                "retention": "verify-or-original",
                "restart": "resume-frozen",
            },
        }
        if version == 2:
            card.update(
                executionPolicy={"mode": "process", "timeoutSeconds": 30},
                identity={
                    "baselineHash": "1" * 64,
                    "strategyHash": "2" * 64,
                    "evaluatorHash": "3" * 64,
                },
                qualification=None,
                semantics=semantic_profile({}, {}, {}),
                assurance=None,
                baselineChecks=None,
            )
        events = []

        def event(kind, phase, group=None, number=None):
            events.append(
                {
                    "seq": len(events) + 1,
                    "kind": kind,
                    "phase": phase,
                    "group": group,
                    "round": number,
                }
            )

        event("prepared", "prepare")
        event("started", "search")
        report_groups, studio_groups = [], []
        arms = ("single",) if mode == "single" else ("direct", "system")
        baseline = {
            "cost": 100,
            "passes": True,
            "exact": True,
            "error": {"mae": 0, "p99": 0, "max": 0},
        }
        for arm, disposition in zip(arms, dispositions):
            identity = {
                "id": f"{arm}-01",
                "arm": arm,
                "repeat": 1,
                "strategy": "direct" if arm == "direct" else "released",
            }
            event("round_completed", "search", identity["id"], 1)
            card["groups"].append({**identity, "baselineCost": 100})
            kept_original = disposition in ("original", "original_error")
            development = {**baseline, "cost": 110 if kept_original else 80}
            locked = {
                "id": "original" if kept_original else "c001",
                "hash": "7" * 64,
                "cost": 100 if kept_original else 80,
                "require_exact": not kept_original,
            }
            failed = disposition in ("rollback", "original_error", "interrupted")
            status = {"original_error": "failed", "interrupted": "interrupted"}.get(
                disposition, "complete"
            )
            retained = "original" if failed or kept_original else "c001"
            record = {
                "status": status,
                "locked": locked,
                "retained": retained,
                "retained_cost": 100 if retained == "original" else 80,
                "seed_commitment": "1" * 64
                if matching_commitments or arm != "system"
                else "2" * 64,
            }
            if status == "complete":
                evaluation = baseline if kept_original else development
                if disposition == "rollback":
                    evaluation = {
                        **evaluation,
                        "passes": False,
                        "exact": False,
                        "error": {"mae": 2, "p99": 3, "max": 4},
                    }
                record.update(evaluation=evaluation, frame_pairs=8)
            row = {"id": "c001", "round": 1, "slot": 1, "category": "exact"}
            report_groups.append(
                {
                    **identity,
                    "report": {
                        "baseline_cost": 100,
                        "baseline_evaluation": baseline,
                        "completed_rounds": 1,
                        "attempts": [{**row, "evaluation": development}],
                        "locked": locked,
                        "audit": record,
                    },
                }
            )
            studio_audit = {
                **_workflow_audit(record, locked, 100, Names(public=False)),
                "sampleUnit": "个样本",
            }
            studio_attempt = {
                **row,
                **development,
                "resources": {},
                "parent": "original",
                "usableParent": True,
            }
            decisions = [
                ("lock", locked["id"], locked["cost"], "locked"),
                ("audit", locked["id"], studio_audit["cost"], studio_audit["status"]),
                ("retained", retained, studio_audit["retainedCost"], "retained"),
            ]
            evolution_nodes = [
                {"id": "original", "kind": "baseline", "column": 0, "cost": 100},
                {
                    **{
                        key: studio_attempt[key]
                        for key in ("id", "round", "slot", "cost", "parent")
                    },
                    "kind": "attempt",
                    "attemptId": "c001",
                    "column": 1,
                    "status": "exact",
                },
                *[
                    {
                        "id": kind,
                        "kind": kind,
                        "column": index,
                        "attemptId": candidate_id,
                        "cost": cost,
                        "status": outcome,
                    }
                    for index, (kind, candidate_id, cost, outcome) in enumerate(
                        decisions, 2
                    )
                ],
            ]
            studio_groups.append(
                {
                    **identity,
                    "locked": locked["id"],
                    "audit": studio_audit,
                    "retained": retained,
                    "retainedCost": studio_audit["retainedCost"],
                    "attempts": [studio_attempt],
                    "rounds": [{"round": 1, "attempts": ["c001"]}],
                    "evolution": {
                        "version": 1,
                        "nodes": [
                            {
                                **node,
                                "title": node["id"],
                                "summary": "Synthetic evidence",
                            }
                            for node in evolution_nodes
                        ],
                        "edges": [
                            {
                                "source": source,
                                "target": target,
                                "kind": kind,
                                "label": "evidence",
                            }
                            for source, target, kind in (
                                ("original", "c001", "parent"),
                                (locked["id"], "lock", "decision"),
                                ("lock", "audit", "decision"),
                                ("audit", "retained", "decision"),
                            )
                        ],
                    },
                }
            )
        event("locking", "lock")
        event("auditing", "audit")
        event("delivering", "delivery")
        event("delivered", "delivery")
        case_metadata = {
            "phase": "audited",
            "intent": intent,
            "selection": card["selection"],
            "budget": budget,
        }
        summary = summarize(
            {
                **case_metadata,
                "mode": mode,
                "adapter": "local",
                "protocol_hash": protocol,
            },
            report_groups,
        )
        studio = _dataset(
            [
                {
                    **case_metadata,
                    "id": "workflow-1",
                    "baseline": {**baseline, "resources": {}},
                    "quality": {
                        "thresholds": card["quality"]["thresholds"],
                        "auditPairs": studio_groups[0]["audit"]["pairs"],
                        "sampleUnit": "个样本",
                    },
                    "groups": studio_groups,
                    "autonomy": {
                        "version": 1,
                        "execution": "delivered",
                        "reason": None,
                        "card": _autonomy_card(card),
                        "events": events,
                    },
                }
            ]
        )
        if version == 2:
            studio["cases"][0]["evidence"] = {}
        for name, value in (
            ("delivery.json", identified),
            ("task-card.json", card),
            ("summary.json", summary),
            ("studio.json", studio),
        ):
            (self.delivery / name).write_bytes(_encode(value))
        (self.delivery / "studio.html").write_text(
            html_document(studio), encoding="utf-8"
        )
        (self.delivery / "report.md").write_text(markdown(summary), encoding="utf-8")
        (self.delivery / "task-card.md").write_text(
            _card_markdown(card), encoding="utf-8"
        )
        if version == 2:
            (self.delivery / "nodes.json").write_bytes(_encode({}))
        return self._seal()

    def _change(self, name, change):
        path = self.delivery / name
        value = json.loads(path.read_bytes())
        change(value)
        path.write_bytes(_encode(value))
        if name == "studio.json":
            (self.delivery / "studio.html").write_text(
                html_document(value), encoding="utf-8"
            )
        self._seal()

    def _assert_error(self, code, **options):
        result = verify_delivery(self.delivery, **options)
        self.assertFalse(result["passed"])
        self.assertEqual(result["errors"][0]["code"], code)
        return result

    def test_valid_bundle_and_trusted_digest(self):
        digest = self._fixture()
        result = verify_delivery(
            self.delivery, expected_sha256=digest.upper(), require_improvement=True
        )
        self.assertTrue(result["passed"], result)
        self.assertEqual(result["decision"], "improvement")
        self.assertEqual(result["trust"], "external_digest_match")
        self._assert_error("trusted_digest_mismatch", expected_sha256="0" * 64)
        self._assert_error("invalid_trusted_digest", expected_sha256="unknown")

    def test_rollback_and_no_evidence_on_original(self):
        for disposition, decision, cost in (
            ("rollback", "rollback", 100),
            ("interrupted", "rollback", 100),
            ("original", "retained", 100),
            ("original_error", "retained", None),
        ):
            with self.subTest(disposition=disposition):
                self._fixture(dispositions=(disposition,))
                result = verify_delivery(self.delivery)
                self.assertTrue(result["passed"], result)
                self.assertEqual(result["decision"], decision)
                self.assertEqual(result["groups"][0]["effective_cost"], cost)
                self.assertTrue(
                    self._assert_error("no_improvement", require_improvement=True)[
                        "valid"
                    ]
                )

    def test_smoke_never_passes_the_improvement_gate(self):
        self._fixture(intent="smoke")
        with redirect_stdout(StringIO()) as stdout:
            self.assertEqual(
                main(
                    [
                        str(self.delivery),
                        "--format",
                        "markdown",
                        "--require-improvement",
                    ]
                ),
                3,
            )
        self.assertIn("smoke", stdout.getvalue())
        self.assertIn("no_improvement", stdout.getvalue())

    def test_legacy_delivery_cannot_satisfy_pilot_gate(self):
        digest = self._fixture(dispositions=("original",))
        result = self._assert_error(
            "pilot_requirements_unmet", expected_sha256=digest, require_pilot=True
        )
        self.assertTrue(result["valid"])
        self.assertEqual(
            result["pilot"]["missing_conditions"],
            ["v2_delivery", "engineering_readiness", "independent_sample_identity"],
        )
        with redirect_stdout(StringIO()):
            self.assertEqual(
                main(
                    [str(self.delivery), "--require-pilot", "--expected-sha256", digest]
                ),
                3,
            )

    def test_pilot_gate_is_independent_of_improvement_and_requires_external_pin(self):
        digest = self._fixture(dispositions=("original",))
        # The checked v1 bytes supply a stable pin for this focused gate test.
        # The mocked semantic verifier supplies the already-validated v2 policy evidence.
        verified = {
            "valid": True,
            "version": 2,
            "decision": "retained",
            "improved": False,
            "groups": [
                {
                    "id": "single-01",
                    "retained": "original",
                    "acceptance": "passed",
                    "sample_set_hash": "a" * 64,
                }
            ],
            "engineering_readiness": {"ready": True, "missing_checks": []},
            "comparison": "not_applicable",
            "unpaired_repeats": [],
        }
        with patch("ispopt.workflow.verification._verify", return_value=verified):
            unpinned = self._assert_error(
                "pilot_requirements_unmet", require_pilot=True
            )
            self.assertEqual(
                unpinned["pilot"]["missing_conditions"], ["trusted_digest"]
            )
            qualifying = verify_delivery(
                self.delivery, expected_sha256=digest, require_pilot=True
            )
            self.assertTrue(qualifying["passed"], qualifying)
            self.assertTrue(qualifying["pilot"]["ready"])
            no_improvement = self._assert_error(
                "no_improvement",
                expected_sha256=digest,
                require_pilot=True,
                require_improvement=True,
            )
            self.assertTrue(no_improvement["pilot"]["ready"])
            verified["groups"][0]["acceptance"] = "failed"
            rollback = self._assert_error(
                "pilot_requirements_unmet", expected_sha256=digest, require_pilot=True
            )
            self.assertEqual(
                rollback["pilot"]["failed_acceptance_groups"], ["single-01"]
            )

    def test_pilot_gate_requires_shared_sample_identity_and_complete_pairs(self):
        digest = self._fixture(dispositions=("original",))
        row = verify_delivery(self.delivery)["groups"][0]
        direct = {**row, "id": "direct-01", "sample_set_hash": "a" * 64}
        system = {**row, "id": "system-01"}
        verified = {
            "valid": True,
            "version": 2,
            "decision": "retained",
            "improved": False,
            "cost_unit": "weighted_llvm_ir_proxy",
            "groups": [direct, system],
            "engineering_readiness": {"ready": True, "missing_checks": []},
            "comparison": "unavailable",
            "unpaired_repeats": [{"repeat": 1, "reason_code": "sample_set_mismatch"}],
        }
        with patch("ispopt.workflow.verification._verify", return_value=verified):

            def assess():
                return verify_delivery(
                    self.delivery, expected_sha256=digest, require_pilot=True
                )

            missing = assess()["pilot"]
            self.assertEqual(
                missing["missing_conditions"],
                ["independent_sample_identity", "comparable_groups"],
            )
            self.assertEqual(missing["missing_sample_identity_groups"], ["system-01"])
            self.assertEqual(missing["unpaired_repeats"], verified["unpaired_repeats"])
            system["sample_set_hash"] = "b" * 64
            conflict = assess()["pilot"]
            self.assertEqual(
                conflict["conflicting_sample_identity_groups"],
                ["direct-01", "system-01"],
            )
            with redirect_stdout(StringIO()) as output:
                self.assertEqual(
                    main(
                        [
                            str(self.delivery),
                            "--format",
                            "markdown",
                            "--require-pilot",
                            "--expected-sha256",
                            digest,
                        ]
                    ),
                    3,
                )
            self.assertIn("sample_set_mismatch", output.getvalue())
            system["sample_set_hash"] = direct["sample_set_hash"]
            self.assertEqual(
                assess()["pilot"]["missing_conditions"], ["comparable_groups"]
            )
            verified.update(comparison="complete", unpaired_repeats=[])
            self.assertTrue(assess()["passed"])

    def test_comparison_missing_pair_disables_claim(self):
        self._fixture(
            mode="comparison",
            dispositions=("passed", "rollback"),
            matching_commitments=False,
        )
        result = verify_delivery(self.delivery)
        self.assertEqual(result["comparison"], "unavailable")
        self.assertTrue(result["passed"], result)
        self._change(
            "summary.json", lambda data: data["comparison"].update(complete=True)
        )
        self._assert_error("invalid_comparison")

    def test_recomputed_checksums_do_not_hide_forged_acceptance(self):
        self._fixture()
        self._change(
            "summary.json",
            lambda data: data["groups"][0]["acceptance"].update(sample_count=None),
        )
        self._assert_error("invalid_acceptance")

    def test_recomputed_checksums_do_not_hide_budget_or_identity_changes(self):
        self._fixture()
        self._change(
            "summary.json", lambda data: data["groups"][0]["attempts"][0].update(slot=2)
        )
        self._assert_error("budget_mismatch")
        self._fixture()
        self._change("task-card.json", lambda data: data.update(protocolHash="3" * 64))
        self._assert_error("identity_mismatch")

    def test_studio_retention_must_agree_even_if_html_is_rebuilt(self):
        self._fixture()
        self._change(
            "studio.json",
            lambda data: data["cases"][0]["groups"][0].update(retained="original"),
        )
        self._assert_error("invalid_studio")

    def test_embedded_studio_data_must_match(self):
        self._fixture()
        path = self.delivery / "studio.html"
        studio = json.loads((self.delivery / "studio.json").read_bytes())
        revised = {**studio, "defaultCase": "forged"}
        path.write_text(
            path.read_text()
            .replace(json_payload(studio), json_payload(revised))
            .replace('"defaultCase":"workflow-1"', '"defaultCase":"forged"', 1)
        )
        self._seal()
        self._assert_error("studio_embedding_mismatch")

    def test_extra_html_script_or_event_attribute_fails_after_rehash(self):
        for injected in ("<script></script>", '<div onclick="alt()"></div>'):
            with self.subTest(injected=injected):
                self._fixture()
                path = self.delivery / "studio.html"
                path.write_text(
                    path.read_text().replace("</body>", injected + "</body>")
                )
                self._seal()
                self._assert_error("invalid_studio_markup")

    def test_extra_report_card_or_studio_claim_fails_after_rehash(self):
        for name, code in (
            ("task-card.json", "invalid_task_card"),
            ("summary.json", "identity_mismatch"),
            ("studio.json", "invalid_studio"),
        ):
            with self.subTest(name=name):
                self._fixture()
                self._change(name, lambda value: value.update(productionQualified=True))
                self._assert_error(code)

    def test_numeric_gate_names_are_public_allowlisted_in_both_versions(self):
        for version in (1, 2):
            with self.subTest(version=version):
                self._fixture(version=version)
                self._change(
                    "task-card.json",
                    lambda value: value["quality"]["numericRules"].append(
                        {"key": "private_custom_gate", "direction": "max", "value": 4}
                    ),
                )
                self._assert_error("invalid_task_card")

    def test_unsafe_and_unexpected_files(self):
        digest = self._fixture()
        report = self.delivery / "report.md"
        report.write_text("altered without rewriting checksum")
        self._assert_error("file_digest_mismatch", expected_sha256=digest)
        self._fixture()
        saved = report.read_bytes()
        report.unlink()
        report.symlink_to("task-card.md")
        self._assert_error("unsafe_file")
        report.unlink()
        report.write_bytes(saved)
        (self.delivery / "extra").touch()
        self._assert_error("invalid_file_set")

    def test_strict_json_never_echoes_invalid_content(self):
        self._fixture()
        file = self.delivery / "task-card.json"
        for raw in (
            b'{"secret":1,"secret":2}',
            b'{"secret":NaN}',
            b'{"secret":1e999}',
            b'{"secret":"\\ud800"}',
            b'{"secret":9007199254740993}',
        ):
            file.write_bytes(raw)
            self._seal()
            self.assertNotIn("secret", json.dumps(self._assert_error("invalid_json")))

    def test_v2_detects_corrupt_evolution_and_nodes_after_rehash(self):
        self._fixture(version=2)
        self._assert_error("invalid_node_evidence")
        self._change(
            "studio.json",
            lambda data: data["cases"][0]["groups"][0]["evolution"]["edges"].append(
                {
                    "source": "original",
                    "target": "original",
                    "kind": "parent",
                    "label": "invalid",
                }
            ),
        )
        self._assert_error("invalid_studio")

    def test_calibration_queue_uses_validated_rejected_slot_and_preserves_lock(self):
        self._fixture()
        self.assertEqual(
            verify_delivery(self.delivery)["calibration_queue"],
            {"status": "not_configured"},
        )
        controls = {
            "version": 1,
            "developmentSamples": 4,
            "holdoutSamples": 8,
            "sampleUnit": "samples",
            "requireDesign": False,
            "regressions": [],
            "maxRelativeCostUncertainty": 0.1,
        }
        checks = development_checks(
            {
                "diagnostics": {
                    "development_sample_count": 4,
                    "cost_uncertainty": {"method": "sensitivity", "relative": 0.4},
                }
            },
            controls,
        )
        check_public(checks, controls, scored=False, passes=False)
        with self.assertRaisesRegex(ValueError, "outside cost risk"):
            check_public(checks, controls, scored=True, passes=True)

        self._fixture(version=2, dispositions=("original",))
        card_path = self.delivery / "task-card.json"
        card = json.loads(card_path.read_bytes())

        def write_evidence(controls, checks):
            card["assurance"] = controls
            card_path.write_bytes(_encode(card))
            (self.delivery / "task-card.md").write_text(
                _card_markdown(card), encoding="utf-8"
            )
            nodes = {
                "trace": {
                    "slots": [
                        {
                            "group": "single-01",
                            "id": "c001",
                            "graphHash": "1" * 64,
                            "structureHash": "2" * 64,
                            "checks": checks,
                        }
                    ]
                }
            }
            (self.delivery / "nodes.json").write_bytes(_encode(nodes))
            self._change(
                "studio.json", lambda value: value["cases"][0].update(evidence=nodes)
            )

        # The semantic validator is independently tested. Isolate how verified
        # slot facts are published and keep the ordinary lock checks in this test.
        with patch("ispopt.workflow.provenance.validate_nodes") as validator:
            write_evidence(None, None)
            self.assertEqual(
                verify_delivery(self.delivery)["calibration_queue"],
                {"status": "not_configured"},
            )
            write_evidence(controls, None)
            self.assertEqual(
                verify_delivery(self.delivery)["calibration_queue"],
                {"status": "configured", "candidates": []},
            )
            write_evidence(controls, checks)
            result = verify_delivery(self.delivery)
            self.assertTrue(result["passed"], result)
            self.assertEqual(result["groups"][0]["retained"], "original")
            self.assertFalse(result["improved"])
            self.assertEqual(
                result["calibration_queue"],
                {
                    "status": "configured",
                    "candidates": [
                        {
                            "group": "single-01",
                            "candidate": "c001",
                            "graph_hash": "1" * 64,
                            "structure_hash": "2" * 64,
                            "method": "sensitivity",
                            "relative": 0.4,
                            "limit": 0.1,
                        }
                    ],
                },
            )
            with redirect_stdout(StringIO()) as output:
                self.assertEqual(main([str(self.delivery), "--format", "markdown"]), 0)
            self.assertIn("`single-01` / `c001`", output.getvalue())
            self.assertIn("relative 0.4 · limit 0.1", output.getvalue())
            validator.side_effect = ValueError("unverified candidate")
            self.assertIsNone(
                self._assert_error("invalid_node_evidence")["calibration_queue"]
            )


if __name__ == "__main__":
    unittest.main()
