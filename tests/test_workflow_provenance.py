"""Integration checks for redacted and externally pinned workflow v2 evidence."""

from copy import deepcopy
from hashlib import sha256
from io import BytesIO
import json
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import test_workflow_autonomous as fixtures

from ispopt.explore.engine import atomic_write, fingerprint, graph_delta, read_json
from ispopt.explore.provider import OpenAICompatibleProvider, ProviderError
from ispopt.studio.__main__ import html_document, json_payload
from ispopt.workflow.autonomous import Blocked
from ispopt.workflow import assurance
from ispopt.workflow.promotion import promote
from ispopt.workflow.provenance import _assemble
from ispopt.workflow.runtime import CheckedAdapter, ManagedExperiment
from ispopt.workflow.verification import (
    VerificationError,
    _validate_card,
    verify_delivery,
)


PROBE_ADAPTER = """
class ProbeFixture:
    name = "probe-evidence-fixture"
    objective = {
        "quality_limits": {"mae": 1, "p99": 2, "max": 3},
        "external_probe_limits": {"output_max_delta": 3, "motion_min_response": 2},
        "cost_model": {"unit": "weighted_llvm_ir_proxy"},
        "audit_sample_unit": "samples",
    }

    def identity(self):
        return {"fixture": "prewritten-reads"}

    def baseline(self):
        graph = {
            "nodes": [{"id": "secret_node", "body": "return p[0];"}], "output": "secret_node"
        }
        return graph, self.evaluate(graph)

    def normalize(self, graph):
        return graph

    def evaluate(self, graph):
        original = graph["nodes"][0]["body"] == "return p[0];"
        return {"passes": True, "exact": True, "cost": 100 if original else 80,
                "error": {"mae": 0, "p99": 0, "max": 0}, "diagnostics": {
                     "fixed_probes": {
                         "interventions": {"motion_min_response": 4 if original else 3},
                         "image_probe_summary": {"PRIVATE_PROBE_CASE": {"max": 2 if original else 1}},
                     },
                }}

    def audit(self, graph, seed):
        result = self.evaluate(graph or self.baseline()[0])
        result["diagnostics"]["sample_set_hash"] = "6" * 64
        return result, 8


def create(config, root):
    return ProbeFixture()
"""


def seal(directory):
    manifest = "".join(
        f"{sha256(path.read_bytes()).hexdigest()}  {path.name}\n"
        for path in sorted(directory.iterdir())
        if path.name != "SHA256SUMS"
    ).encode()
    (directory / "SHA256SUMS").write_bytes(manifest)
    return sha256(manifest).hexdigest()


def qualification():
    return {
        "version": 1,
        "moduleId": "other",
        "originalFamilyHash": "4" * 64,
        "tier": "fixture",
        "bitDepth": 10,
        "width": 64,
        "height": 64,
        "resolutionClass": "primary",
        "alignment": 16,
        "dataSplit": "unseen-module",
        "independentHoldout": True,
        "scenes": ["boundary", "extreme"],
        "holdoutSplits": ["scene"],
    }


class ProvenanceIntegrationTests(unittest.TestCase):
    setUp = fixtures.AutonomousTests.setUp
    write_project = fixtures.AutonomousTests.write_project
    calls = fixtures.AutonomousTests.calls
    prepare = fixtures.AutonomousTests.prepare
    resume = fixtures.AutonomousTests.resume

    def assemble_changes(self, nodes):
        return _assemble(
            nodes["trace"],
            read_json(self.delivery / "summary.json"),
            read_json(self.delivery / "task-card.json"),
            read_json(self.delivery / "delivery.json"),
            read_json(self.delivery / "studio.json"),
        )

    def test_uncontracted_slot_cannot_claim_passing_fixed_probes(self):
        self.config["budget"] = {"rounds": 1, "batch": 1, "repeats": 1}
        self.write_project()
        self.prepare()
        self.resume()
        card = read_json(self.delivery / "task-card.json")
        self.assertFalse(card.get("fixedProbes"))
        nodes = read_json(self.delivery / "nodes.json")
        self.assertEqual(self.assemble_changes(nodes), nodes)
        slot = nodes["trace"]["slots"][0]
        self.assertEqual(slot["probeStatus"], "unknown")
        slot.update(probeStatus="passed", probeHash="5" * 64)
        with self.assertRaises(ValueError):
            self.assemble_changes(nodes)

    def test_anonymous_fixed_probe_readings_and_independent_sample_identity_recompute(
        self,
    ):
        self.config.update(
            intent="exploration", budget={"rounds": 1, "batch": 1, "repeats": 1}
        )
        self.write_project()
        (self.path / "adapter.py").write_text(PROBE_ADAPTER)
        card = self.prepare()
        lower, upper = map(
            assurance.probe_id, ("motion_min_response", "output_max_delta")
        )
        self.assertEqual(
            card["fixedProbes"],
            {
                lower: {"limit": 2, "direction": "min", "baseline": 4},
                upper: {"limit": 3, "direction": "max", "baseline": 2},
            },
        )
        result = self.resume()
        verified = verify_delivery(
            self.delivery, expected_sha256=result["sha256sums_sha256"]
        )
        self.assertTrue(verified["passed"], verified["errors"])
        nodes = read_json(self.delivery / "nodes.json")
        before = deepcopy(nodes)
        self.assertEqual(self.assemble_changes(nodes), before)
        self.assertEqual(nodes, before)
        slot = nodes["trace"]["slots"][0]
        self.assertEqual(slot["probeStatus"], "passed")
        self.assertEqual(slot["probeReadings"], {lower: 3, upper: 1})
        self.assertEqual(nodes["trace"]["audit"][0]["sampleSetHash"], "6" * 64)
        n11 = next(item for item in nodes["nodes"] if item["stage"] == "N11")
        self.assertEqual(n11["artifacts"]["sampleSetHash"], "6" * 64)
        outcome = read_json(self.delivery / "summary.json")["groups"][0]["acceptance"]
        self.assertEqual(outcome["sample_set_hash"], "6" * 64)
        self.assertNotIn("PRIVATE_PROBE_CASE", json.dumps(nodes))
        changed = deepcopy(nodes)
        changed["trace"]["slots"][0]["probeReadings"][upper] = 2
        with self.assertRaises(ValueError):
            self.assemble_changes(changed)

    def test_known_signed_response_limits_verify_only_with_bound_fixed_probes(self):
        self.config.update(
            intent="exploration", budget={"rounds": 1, "batch": 1, "repeats": 1}
        )
        self.write_project()
        source = PROBE_ADAPTER.replace(
            '"motion_min_response": 2',
            '"static_reference_min_response": -4, "flash_max_response": -0.5',
        ).replace(
            '"motion_min_response": 4 if original else 3',
            '"static_reference_min_response": -3 if original else -2, '
            '"flash_max_response": -2 if original else -1',
        )
        (self.path / "adapter.py").write_text(source)
        frozen = self.prepare()
        definitions = frozen["fixedProbes"]
        signed_names = ("static_reference_min_response", "flash_max_response")
        numeric = {item["key"]: item for item in frozen["quality"]["numericRules"]}
        for name in signed_names:
            self.assertEqual(
                numeric[name]["value"], definitions[assurance.probe_id(name)]["limit"]
            )
            self.assertLess(numeric[name]["value"], 0)
        result = self.resume()
        checked = verify_delivery(
            self.delivery, expected_sha256=result["sha256sums_sha256"]
        )
        self.assertTrue(checked["passed"], checked["errors"])
        summary = read_json(self.delivery / "summary.json")

        def rule(card, key):
            return next(
                item for item in card["quality"]["numericRules"] if item["key"] == key
            )

        for key in (
            "mae",
            "output_max_delta",
            "coarse_intervention_min_changed_pixels",
        ):
            tampered = deepcopy(frozen)
            if key == "coarse_intervention_min_changed_pixels":
                tampered["quality"]["numericRules"].append(
                    {"key": key, "direction": "min", "value": -1}
                )
            else:
                rule(tampered, key)["value"] = -1
            tampered["fixedProbes"][assurance.probe_id(key)] = {
                "limit": -1,
                "direction": "min"
                if key == "coarse_intervention_min_changed_pixels"
                else "max",
                "baseline": 0,
            }
            with self.subTest(key=key), self.assertRaises(VerificationError) as failure:
                _validate_card(tampered, summary, 2)
            self.assertEqual(failure.exception.code, "invalid_task_card")

        missing = deepcopy(frozen)
        missing.pop("fixedProbes")
        with self.assertRaises(VerificationError):
            _validate_card(missing, summary, 2)
        changed = deepcopy(frozen)
        rule(changed, signed_names[0])["value"] = -5
        atomic_write(self.delivery / "task-card.json", changed)
        resealed = verify_delivery(self.delivery, expected_sha256=seal(self.delivery))
        self.assertFalse(resealed["passed"])
        self.assertEqual(resealed["errors"][0]["code"], "invalid_task_card")

    def admit_fixture_workpoint(self):
        adapter_path = self.path / "adapter.py"
        source = adapter_path.read_text()
        source = source.replace(
            '        "cost_model":',
            f'        "qualification": {qualification()!r},\n        "cost_model":',
        )
        source = source.replace("if graph is not None:", "if False:")
        adapter_path.write_text(source)
        self.config["mode"] = "comparison"
        self.config["intent"] = "exploration"
        self.write_project()

    def test_measurement_seal_rejects_changed_parent_graph_and_audit_identity(self):
        self.prepare()
        with patch.object(ManagedExperiment, "lock", side_effect=KeyboardInterrupt):
            with self.assertRaisesRegex(Blocked, "interrupted"):
                self.resume()
        self.assertEqual(len(self.calls()), 2)
        ledger_path = self.run_dir / "groups/single-01/state.json"
        original = read_json(ledger_path)
        for kind in ("parent", "graph"):
            ledger = read_json(ledger_path)
            candidate = ledger["attempts"][-1]
            if kind == "parent":
                candidate["parent"] = "c001"
                parent = ledger["attempts"][0]
            else:
                candidate["graph"]["nodes"][0]["body"] = "ALTERED_LOCAL_GRAPH"
                parent = ledger["baseline"]
            candidate["hash"] = fingerprint(candidate["graph"])
            candidate["graph_delta"] = graph_delta(parent["graph"], candidate["graph"])
            atomic_write(ledger_path, ledger)
            with (
                self.subTest(kind=kind),
                self.assertRaisesRegex(Blocked, "measurement_changed"),
            ):
                self.resume()
            atomic_write(ledger_path, original)
        drift = read_json(ledger_path)
        drift["identity"] = {"fixture": 7}
        atomic_write(ledger_path, drift)
        with self.assertRaisesRegex(Blocked, "task_card_changed"):
            self.resume()
        self.assertEqual(len(self.calls()), 2)

    def test_committed_audit_is_reused_after_publication_interruption(self):
        self.prepare()
        with patch(
            "ispopt.workflow.autonomous._write_delivery", side_effect=KeyboardInterrupt
        ):
            with self.assertRaisesRegex(Blocked, "interrupted"):
                self.resume()
        self.assertEqual(
            read_json(self.run_dir / "experiment.json")["phase"], "audited"
        )
        with patch.object(
            CheckedAdapter, "audit", side_effect=AssertionError("audit called again")
        ):
            result = self.resume()
        checked = verify_delivery(
            self.delivery, expected_sha256=result["sha256sums_sha256"]
        )
        self.assertTrue(checked["passed"], checked["errors"])
        self.assertEqual(checked["version"], 2)
        events = read_json(self.run_dir / "autonomy.json")["events"]
        self.assertEqual(sum(event["kind"] == "audit_recorded" for event in events), 1)
        self.assertEqual(len(self.calls()), 2)

    def test_release_evidence_reads_real_v2_bytes_and_blocks_fixture_promotion(self):
        self.admit_fixture_workpoint()
        self.prepare()
        result = self.resume()
        expected = result["sha256sums_sha256"]
        checked = verify_delivery(self.delivery, expected_sha256=expected)
        self.assertTrue(checked["passed"], checked["errors"])
        self.assertEqual(checked["version"], 2)
        self.assertEqual(checked["comparison"], "complete")
        card = read_json(self.delivery / "task-card.json")
        self.assertEqual(card["qualification"]["tier"], "fixture")
        provider = card["provider"]["fingerprint"]
        matrix = self.path / "matrix.json"
        atomic_write(
            matrix,
            {
                "version": 1,
                "candidate": {
                    "strategyHash": card["identity"]["strategyHash"],
                    "providerFingerprint": provider,
                    "deliveries": [{"path": self.delivery.name, "sha256": expected}],
                },
                "fallback": {
                    "strategyHash": "8" * 64,
                    "providerFingerprint": provider,
                    "deliveries": [],
                },
            },
        )
        report = promote(matrix)
        self.assertEqual(report["decision"], "blocked")
        self.assertEqual(report["candidate"]["verified_deliveries"], 1)
        self.assertIn(
            "requires_unseen_real_module", report["candidate"]["modules"][0]["gaps"]
        )
        self.assertIn(
            "requires_sandbox_execution", report["candidate"]["modules"][0]["gaps"]
        )

    def test_self_resealed_trace_cannot_replace_an_earlier_parent_edge(self):
        self.prepare()
        result = self.resume()
        self.assertTrue(
            verify_delivery(self.delivery, expected_sha256=result["sha256sums_sha256"])[
                "passed"
            ]
        )
        nodes_path = self.delivery / "nodes.json"
        studio_path = self.delivery / "studio.json"
        nodes = read_json(nodes_path)
        studio = read_json(studio_path)
        nodes["trace"]["slots"][0]["parent"] = "c002"
        self.write_evidence_views(nodes, studio)
        pin = seal(self.delivery)
        self.assertNotEqual(pin, result["sha256sums_sha256"])
        pinned = verify_delivery(
            self.delivery, expected_sha256=result["sha256sums_sha256"]
        )
        self.assertEqual(pinned["errors"][0]["code"], "trusted_digest_mismatch")
        internally_resealed = verify_delivery(self.delivery)
        self.assertEqual(
            internally_resealed["errors"][0]["code"], "invalid_node_evidence"
        )

    def write_evidence_views(self, nodes, studio):
        studio["cases"][0]["evidence"] = nodes
        (self.delivery / "nodes.json").write_text(json_payload(nodes) + "\n")
        (self.delivery / "studio.json").write_text(json_payload(studio) + "\n")
        (self.delivery / "studio.html").write_text(html_document(studio))

    def test_original_duplicates_complete_and_all_public_parent_artifacts_resolve(self):
        def propose(request):
            return {
                "candidates": [
                    {
                        "parent": "original",
                        "hypothesis": "Match the recorded original",
                        "graph": request["context"]["baseline"]["graph"],
                    }
                ]
            }

        provider = SimpleNamespace(propose=propose)
        identity = {"kind": "local", "fingerprint": "4" * 64}
        with patch(
            "ispopt.workflow.autonomous._provider", return_value=(provider, identity)
        ):
            self.prepare()
            result = self.resume()
        verified = verify_delivery(
            self.delivery, expected_sha256=result["sha256sums_sha256"]
        )
        self.assertTrue(verified["passed"], verified["errors"])
        decisions = verified["groups"]
        self.assertEqual(decisions[0]["retained"], "original")
        ledger = read_json(self.run_dir / "groups/single-01/state.json")
        self.assertEqual(
            [row["duplicate_of"] for row in ledger["attempts"]], ["original", "c001"]
        )
        studio = read_json(self.delivery / "studio.json")["cases"][0]["groups"][0]
        self.assertEqual(
            [row["duplicateOf"] for row in studio["attempts"]], ["original", "c001"]
        )
        nodes = read_json(self.delivery / "nodes.json")["nodes"]
        earlier = {}
        for node in nodes:
            for link in node["parentArtifacts"]:
                self.assertEqual(earlier[link["nodeId"]], link["hash"])
            self.assertNotIn(node["nodeId"], earlier)
            earlier[node["nodeId"]] = node["artifacts"]["hash"]
        locks = [node for node in nodes if node["stage"] == "N10"]
        self.assertEqual(len(locks), 1)
        self.assertEqual(locks[0]["artifacts"]["lockedHash"], ledger["locked"]["hash"])

    def test_provider_trace_keeps_retry_usage_and_unsupported_token_fields_unknown(
        self,
    ):
        seen = []
        provider = SimpleNamespace(usage={})

        def propose(request):
            number = request["context"]["round"]
            seen.append(number)
            provider.usage = {"requestBytes": 125, "inputTokens": 50}
            if seen == [1]:
                raise ProviderError("PRIVATE_PROVIDER_ERROR")
            provider.usage.update(responseBytes=75)
            if number == 2:
                provider.usage["outputTokens"] = 7
            return {
                "candidates": [
                    {
                        "parent": "original",
                        "hypothesis": "PRIVATE_FIXTURE_HYPOTHESIS",
                        "graph": {
                            "nodes": [
                                {
                                    "id": "secret_node",
                                    "body": f"return p[0] + {number};",
                                }
                            ],
                            "output": "secret_node",
                        },
                    }
                ]
            }

        provider.propose = propose
        identity = {"kind": "local", "fingerprint": "4" * 64}
        with patch(
            "ispopt.workflow.autonomous._provider", return_value=(provider, identity)
        ):
            self.prepare()
            result = self.resume()
        self.assertEqual(seen, [1, 1, 2])
        verified = verify_delivery(
            self.delivery, expected_sha256=result["sha256sums_sha256"]
        )
        self.assertTrue(verified["passed"], verified["errors"])
        nodes_path = self.delivery / "nodes.json"
        calls = read_json(nodes_path)["trace"]["calls"]
        self.assertEqual(
            [
                (call["disposition"], call["inputTokens"], call["outputTokens"])
                for call in calls
            ],
            [
                ("transport_error", 50, None),
                ("received", 50, None),
                ("received", 50, 7),
            ],
        )
        self.assertNotIn("PRIVATE_", nodes_path.read_text())
        nodes = read_json(nodes_path)
        node = next(item for item in nodes["nodes"] if item["stage"] == "N4")
        self.assertEqual(node["failureClass"], "transport_error")
        self.assertEqual(node["artifacts"]["inputTokens"], 50)
        self.assertIsNone(node["artifacts"]["outputTokens"])
        node["artifacts"]["inputTokens"] = 51
        self.write_evidence_views(nodes, read_json(self.delivery / "studio.json"))
        seal(self.delivery)
        self.assertEqual(
            verify_delivery(self.delivery)["errors"][0]["code"], "invalid_node_evidence"
        )


class TokenExtractionTests(unittest.TestCase):
    def test_openai_token_reporting_remains_optional_and_validated(self):
        provider = OpenAICompatibleProvider(
            "https://fixture.invalid/v1/chat/completions",
            "fixture-model",
            "fixture-key",
            1,
        )
        fixture = {
            "choices": [{"message": {"content": '{"candidates":[]}'}}],
            "usage": {
                "prompt_tokens": 11,
                "completion_tokens": 3,
                "private_unreported_field": 9,
            },
        }

        def response():
            return BytesIO(json.dumps(fixture).encode())

        provider.opener = Mock()
        provider.opener.open.side_effect = lambda *args, **kwargs: response()
        self.assertEqual(provider.propose({}), {"candidates": []})
        self.assertEqual(provider.usage["inputTokens"], 11)
        self.assertEqual(provider.usage["outputTokens"], 3)
        fixture["usage"].update(prompt_tokens=True, completion_tokens=-5)
        provider.propose({})
        self.assertEqual(set(provider.usage), {"requestBytes", "responseBytes"})


if __name__ == "__main__":
    unittest.main()
