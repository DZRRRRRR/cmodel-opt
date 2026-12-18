"""Public prestudy evidence is structurally redacted and self-consistent."""

from copy import deepcopy
import json
from pathlib import Path
import unittest

from ispopt.workflow.study_evidence import validate_report


_REQUEST = "a" * 64
_RESPONSE = "b" * 64


def stage(phase, status="completed"):
    minute = {"behavior": 0, "critique": 1}[phase]
    start = f"2026-12-19T00:0{minute}:00.000000Z"
    end = f"2026-12-19T00:0{minute}:01.000000Z"
    return {
        "phase": phase,
        "status": status,
        "startedAt": start,
        "endedAt": None if status == "interrupted" else end,
        "durationMs": None if status == "interrupted" else 1000,
        "requestHash": _REQUEST,
        "responseHash": _RESPONSE if status == "completed" else None,
        "usage": {}
        if status == "interrupted"
        else {"requestBytes": 123, "outputTokens": 0},
    }


def check(status, size, error, tolerance=0):
    return {
        "status": status,
        "domain_size": str(size),
        "checked": min(4096, size),
        "max_error": str(error),
        "tolerance": str(tolerance),
    }


def route(identifier, verdict="advance", status="shortlisted", result=None):
    return {"id": identifier, "verdict": verdict, "status": status, "check": result}


def report(status, stages=(), routes=(), selected=()):
    return {
        "status": status,
        "calls": len(stages),
        "stages": list(stages),
        "routes": list(routes),
        "selected": list(selected),
    }


def ready():
    return report(
        "ready",
        (stage("behavior"), stage("critique")),
        (
            route("r1", result=check("exhaustive_domain", 7, 1, 1)),
            route("r3", result=check("sampled_domain", 2**64, 0)),
            route("r4", result=check("sampled_domain", 5000, 0)),
            route("r2"),
        ),
        ("r3", "r4"),
    )


class PublicStudyEvidenceTests(unittest.TestCase):
    def test_partial_states_are_allowed_only_in_an_incomplete_report(self):
        for partial in (report("pending"), report("in_progress", (stage("behavior"),))):
            with self.subTest(partial=partial["status"]):
                validate_report(partial)
                with self.assertRaises(ValueError):
                    validate_report(partial, complete=True)

    def test_complete_states_include_fallback_and_no_selection(self):
        for disposition in ("invalid_response", "transport_error", "interrupted"):
            validate_report(
                report("fallback", (stage("behavior", disposition),)), complete=True
            )
            validate_report(
                report(
                    "fallback",
                    (stage("behavior"), stage("critique", disposition)),
                ),
                complete=True,
            )
        validate_report(
            report(
                "no_selection",
                (stage("behavior"), stage("critique")),
                (
                    route("r1", "reject", "rejected", check("exhaustive_domain", 1, 0)),
                    route(
                        "r2",
                        "revise",
                        "needs_revision",
                        check("counterexample", 8192, 2),
                    ),
                    route("r3", status="invalid_claim"),
                    route(
                        "r4",
                        status="contradicted",
                        result=check("counterexample", 1, 2**64 - 1),
                    ),
                ),
            ),
            complete=True,
        )
        validate_report(ready(), complete=True)

    def test_report_rejects_impossible_status_and_chronology(self):
        valid = ready()
        changes = (
            {**valid, "status": "no_selection"},
            {**valid, "calls": True},
            {**valid, "calls": 1},
            {**valid, "stages": list(reversed(valid["stages"]))},
            {
                **valid,
                "stages": [stage("behavior", "invalid_response"), stage("critique")],
            },
            report("fallback", (stage("behavior", "interrupted"),), (route("r1"),)),
            {
                **valid,
                "stages": [
                    stage("behavior"),
                    {**stage("critique"), "startedAt": "2026-12-19T00:00:00.000000Z"},
                ],
            },
            {
                **valid,
                "stages": [
                    stage("behavior"),
                    {**stage("critique"), "endedAt": "2026-02-30T00:01:00.000000Z"},
                ],
            },
        )
        for changed in changes:
            with self.subTest(changed=changed), self.assertRaises(ValueError):
                validate_report(changed, complete=True)

    def test_report_rejects_altered_formula_summaries_and_selection(self):
        checks = (
            {"domain_size": "18446744073709551617"},
            {"domain_size": "04096"},
            {"checked": 4095},
            {"checked": True},
            {"status": "exhaustive_domain"},
            {"status": "counterexample"},
            {"max_error": "1"},
            {"max_error": 0},
            {"tolerance": "18446744073709551616"},
        )
        for changed in checks:
            invalid = ready()
            invalid["routes"][1]["check"].update(changed)
            with self.subTest(changed=changed), self.assertRaises(ValueError):
                validate_report(invalid, complete=True)
        for selected in ([], ["r4", "r3"], ["r1", "r3"], ["r3"], ["r3", "r3"]):
            with self.subTest(selected=selected), self.assertRaises(ValueError):
                validate_report({**ready(), "selected": selected}, complete=True)
        for changes in (
            {"id": "r3"},
            {"status": "contradicted"},
            {"verdict": "reject"},
        ):
            invalid = ready()
            invalid["routes"][2].update(changes)
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                validate_report(invalid, complete=True)

    def test_report_rejects_private_values_at_every_nested_level(self):
        valid = ready()
        secret = {"raw": "private-formula-or-payload"}
        changes = (
            ((), secret),
            (("stages", 0), secret),
            (("stages", 0, "usage"), secret),
            (("routes", 0), {"claim": secret}),
            (("routes", 0, "check"), {"witness": secret}),
            (("stages", 0), {"requestHash": secret["raw"]}),
            (("stages", 0, "usage"), {"inputTokens": 2**53}),
        )
        for path, changed in changes:
            invalid = deepcopy(valid)
            target = invalid
            for key in path:
                target = target[key]
            target.update(changed)
            with self.subTest(path=path), self.assertRaises(ValueError) as error:
                validate_report(invalid, complete=True)
            self.assertNotIn(secret["raw"], str(error.exception))

    def test_public_node_and_trace_schema_accept_both_n4_artifact_shapes(self):
        try:
            from jsonschema import Draft202012Validator
        except ImportError:
            self.skipTest("Optional jsonschema dependency is unavailable")
        schema_path = (
            Path(__file__).resolve().parents[1] / "docs/contracts/nodes-v1.schema.json"
        )
        schema = json.loads(schema_path.read_text())
        Draft202012Validator.check_schema(schema)
        node = {
            "runId": "e" * 48,
            "nodeId": "N4/single-01/prestudy/behavior",
            "stage": "N4",
            "group": "single-01",
            "candidateId": None,
            "owner": "provider",
            "toolIdentity": {
                "id": "local",
                "version": _REQUEST,
                "configHash": _RESPONSE,
            },
            "parentArtifacts": [],
            "inputHashes": [_REQUEST],
            "status": "failed",
            "startedAt": "2026-12-19T00:00:00.000000Z",
            "endedAt": "2026-12-19T00:00:01.000000Z",
            "failureClass": "invalid_response",
            "artifacts": {
                "hash": _RESPONSE,
                "stage": stage("behavior", "invalid_response"),
                "routes": [],
                "selected": [],
            },
        }
        validator = Draft202012Validator(
            {"$defs": schema["$defs"], "$ref": "#/$defs/node"}
        )
        validator.validate(node)
        legacy = {
            **node,
            "nodeId": "N4/single-01/001/1",
            "failureClass": "transport_error",
            "artifacts": {
                "hash": _RESPONSE,
                "requestHash": _REQUEST,
                "responseHash": None,
                "attempt": 1,
                "round": 1,
                "durationMs": 1,
                "inputTokens": None,
                "outputTokens": None,
            },
        }
        validator.validate(legacy)
        validator = Draft202012Validator(
            {"$defs": schema["$defs"], "$ref": "#/$defs/prestudyReport"}
        )
        validator.validate(ready())
        private = ready()
        private["routes"][0]["check"]["witness"] = {"inputs": {"x": 1}}
        self.assertFalse(validator.is_valid(private))


if __name__ == "__main__":
    unittest.main()
