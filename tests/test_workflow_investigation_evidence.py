"""Public shape and sequence checks for the source investigation ledger."""

import json
from pathlib import Path
import unittest

from ispopt.workflow.investigation_evidence import validate_round


def step(index, status="supported", **overrides):
    measured = status in (
        "supported",
        "reference_mismatch",
        "information_loss",
        "decoder_violation",
        "arithmetic_mismatch",
    )
    record = {
        "index": index,
        "status": status,
        "id": "d1" if measured else None,
        "source": "source_exhaustive" if measured else None,
        "checked": 4 if measured else None,
        "domainSize": "4" if measured else None,
        "buckets": 2 if measured else None,
        "ambiguousBuckets": 0 if measured else None,
        "minimumWorstError": "0" if measured else None,
        "maxError": "0" if measured else None,
        "tolerance": "0" if measured else None,
        "repairBits": None,
        "decoderViolation": False if measured else None,
        "startedAt": f"2026-12-18T00:00:{index:02}.000000Z",
        "endedAt": f"2026-12-18T00:00:{index:02}.000000Z",
        "requestHash": "a" * 64,
        "responseHash": "b" * 64,
        "durationMs": 0,
        "usage": {},
    }
    if status in ("interrupted", "invalid_response", "transport_error"):
        record["responseHash"] = None
    if status == "interrupted":
        record.update(endedAt=None, durationMs=None)
    record.update(overrides)
    return record


def prepare():
    return [
        step(index, status)
        for index, status in enumerate(
            ("understood", "modeled", "challenged", "invented"),
            start=1,
        )
    ]


def report(steps, stop="in_progress", selected=()):
    return {"round": 1, "steps": steps, "selected": list(selected), "stop": stop}


class InvestigationEvidenceTests(unittest.TestCase):
    def test_all_seven_steps_can_conclude(self):
        evidence = report(
            [*prepare(), step(5), step(6, id="d2"), step(7, "concluded")],
            "concluded",
            ["d1", "d2"],
        )
        self.assertIsNone(validate_round(evidence, limit=3, complete=True))

    def test_selection_needs_two_distinct_routes_and_latest_support(self):
        cases = (
            report([*prepare(), step(5), step(6)], "step_limit", ["d1"]),
            report([*prepare(), step(5), step(6), step(7, "concluded")], "concluded"),
            report(
                [*prepare(), step(5), step(6, id="d2"), step(7, "supported", id="d8")],
                "step_limit",
                ["d3"],
            ),
            report(
                [
                    *prepare(),
                    step(5),
                    step(6, id="d2"),
                    step(7, "arithmetic_mismatch", maxError="1"),
                ],
                "step_limit",
                ["d1"],
            ),
        )
        for evidence in cases:
            with self.subTest(evidence=evidence), self.assertRaises(ValueError):
                validate_round(
                    evidence, limit=len(evidence["steps"]) - 4, complete=True
                )

    def test_order_limit_and_incomplete_states(self):
        cases = (
            (report([step(1)]), 3, False),
            (report([step(1, "understood"), step(2, "challenged")]), 3, False),
            (report([step(1, "understood"), step(3, "modeled")]), 3, False),
            (report(prepare()), 3, True),
            (report([*prepare(), step(5)], "in_progress"), 1, False),
            (report([*prepare(), step(5), step(6)], "step_limit"), 1, True),
            (report([*prepare(), step(5, "invented")]), 3, False),
        )
        for evidence, limit, complete in cases:
            with self.subTest(evidence=evidence), self.assertRaises(ValueError):
                validate_round(evidence, limit=limit, complete=complete)
        validate_round(report(prepare()[:2]), limit=3)
        validate_round(
            report([*prepare(), step(5)], "step_limit"), limit=1, complete=True
        )

    def test_failures_and_duplicate_stop_immediately(self):
        for status in ("interrupted", "invalid_response", "transport_error"):
            evidence = report([step(1, status)], "fallback")
            validate_round(evidence, limit=3, complete=True)
            with self.assertRaises(ValueError):
                validate_round(
                    report([step(1, status), step(2, "modeled")], "fallback"), limit=3
                )
        validate_round(
            report([*prepare(), step(5), step(6, "duplicate")], "stalled"),
            limit=3,
            complete=True,
        )
        with self.assertRaises(ValueError):
            validate_round(
                report([*prepare(), step(5), step(6, "duplicate"), step(7)], "stalled"),
                limit=3,
            )

    def test_measured_status_precedence(self):
        full = {
            "source": "reference_mismatch",
            "checked": 4096,
            "domainSize": "18446744073709551616",
            "ambiguousBuckets": 1,
            "minimumWorstError": "9223372036854775808",
            "maxError": "18446744073709551615",
            "repairBits": 16,
            "decoderViolation": True,
        }
        cases = [
            ("reference_mismatch", full),
            ("information_loss", {**full, "source": "source_sampled"}),
            (
                "decoder_violation",
                {
                    **full,
                    "source": "source_sampled",
                    "tolerance": "9223372036854775808",
                },
            ),
            (
                "arithmetic_mismatch",
                {
                    **full,
                    "source": "source_sampled",
                    "tolerance": "9223372036854775808",
                    "decoderViolation": False,
                },
            ),
            (
                "supported",
                {
                    **full,
                    "source": "source_sampled",
                    "tolerance": "18446744073709551615",
                    "decoderViolation": False,
                },
            ),
        ]
        for status, fields in cases:
            with self.subTest(status=status):
                validate_round(
                    report([*prepare(), step(5, status, **fields)], "step_limit"),
                    limit=1,
                )
                wrong = (
                    "reference_mismatch"
                    if status != "reference_mismatch"
                    else "supported"
                )
                with self.assertRaises(ValueError):
                    validate_round(
                        report([*prepare(), step(5, wrong, **fields)], "step_limit"),
                        limit=1,
                    )

    def test_bad_types_and_unpublished_data_are_rejected(self):
        malformed = (
            {"checked": True},
            {"domainSize": "004"},
            {"minimumWorstError": 0},
            {"repairBits": 17},
            {"decoderViolation": None},
            {"id": "private"},
            {"usage": {"raw": "private"}},
            {"responseHash": None},
            {"startedAt": "2026-12-18T00:00:00.000000Z"},
            {"expression": "private"},
        )
        for override in malformed:
            with self.subTest(override=override), self.assertRaises(ValueError):
                validate_round(
                    report([*prepare(), step(5, **override)], "step_limit"), limit=1
                )
        with self.assertRaises(ValueError):
            validate_round(report([step(1, "understood", id="d1")]), limit=1)

    def test_public_schema_validates_new_report_and_node(self):
        try:
            from jsonschema import Draft202012Validator
        except ImportError:
            self.skipTest("Optional jsonschema dependency is unavailable")
        path = (
            Path(__file__).resolve().parents[1] / "docs/contracts/nodes-v1.schema.json"
        )
        schema = json.loads(path.read_text())
        Draft202012Validator.check_schema(schema)
        # The standalone report subdocument must omit the node bundle's top-level constraints.
        validator = Draft202012Validator(
            {"$defs": schema["$defs"], "$ref": "#/$defs/investigationReport"}
        )
        validator.validate(report([*prepare(), step(5)], "step_limit"))
        self.assertFalse(validator.is_valid(report([step(1)])))
        self.assertFalse(validator.is_valid(report([step(1, "understood", id="d1")])))

        node_validator = Draft202012Validator(
            {"$defs": schema["$defs"], "$ref": "#/$defs/node"}
        )
        evidence = step(5, "arithmetic_mismatch", maxError="1")
        node = {
            "runId": "a" * 48,
            "nodeId": "N4/single-01/r1/investigate/5",
            "stage": "N4",
            "group": "single-01",
            "candidateId": None,
            "owner": "provider",
            "toolIdentity": {
                "id": "local",
                "version": "b" * 64,
                "configHash": "c" * 64,
            },
            "parentArtifacts": [],
            "inputHashes": ["d" * 64],
            "status": "passed",
            "startedAt": evidence["startedAt"],
            "endedAt": evidence["endedAt"],
            "failureClass": None,
            "artifacts": {"hash": "e" * 64, "step": evidence, "round": 1},
        }
        node_validator.validate(node)
        self.assertFalse(
            node_validator.is_valid(
                {**node, "status": "failed", "failureClass": "interrupted"}
            )
        )


if __name__ == "__main__":
    unittest.main()
