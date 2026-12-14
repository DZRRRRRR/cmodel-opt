import unittest

from ispopt.workflow.area import (
    compare_to_baseline,
    make_request,
    make_response,
    validate_response,
)


class AreaContractTests(unittest.TestCase):
    def setUp(self):
        self.base = self.request("a")
        self.candidate = self.request("b")

    def request(self, candidate, **overrides):
        return make_request(
            **{
                "run": "fixture",
                "group": "single-01",
                "candidate_hash": candidate * 64,
                "baseline_hash": "a" * 64,
                "input_hash": "c" * 64,
                "constraints_hash": "d" * 64,
                "config_hash": "e" * 64,
                "input_ref": "artifact:fixture",
                "scope": "fixture top module",
                "quantity": "physical_area",
                "unit": "um2",
                **overrides,
            }
        )

    def success(self, request, value, **overrides):
        return make_response(
            request,
            **{
                "status": "success",
                "value": value,
                "tool": {"name": "fixture", "version": "1"},
                "uncertainty_reason": "fixture does not estimate uncertainty",
                "report": {"ref": "artifact:report", "sha256": "f" * 64},
                **overrides,
            },
        )

    def test_success_zero_baseline_and_zero_uncertainty(self):
        result = compare_to_baseline(
            self.candidate,
            self.success(self.candidate, 0, uncertainty=0, uncertainty_reason=None),
            self.base,
            self.success(self.base, 100),
        )
        self.assertEqual(
            result,
            {
                "comparable": True,
                "reason": None,
                "delta": -100,
                "percent": -100,
                "unit": "um2",
            },
        )
        result = compare_to_baseline(
            self.candidate,
            self.success(self.candidate, 5),
            self.base,
            self.success(self.base, 0),
        )
        self.assertEqual(result["delta"], 5)
        self.assertIsNone(result["percent"])

    def test_unavailable_and_invalid_responses(self):
        for status in ("not_configured", "timeout", "invalid", "failed"):
            with self.subTest(status=status):
                outcome = make_response(
                    self.candidate,
                    status=status,
                    diagnostic="fixture",
                    tool=None
                    if status == "not_configured"
                    else {"name": "fixture", "version": "1"},
                )
                self.assertIsNone(outcome["value"])
                result = compare_to_baseline(
                    self.candidate, outcome, self.base, self.success(self.base, 0)
                )
                self.assertEqual(result["reason"], "measurement_unavailable")
                self.assertIsNone(result["delta"])
        for bad in (-1, float("inf"), True, None):
            with self.subTest(value=bad), self.assertRaises(ValueError):
                self.success(self.candidate, bad)
        with self.assertRaisesRegex(ValueError, "uncertainty"):
            self.success(self.candidate, 2, uncertainty_reason=None)

    def test_binding_and_comparability(self):
        response = self.success(self.candidate, 80)
        for field, value in (
            ("candidate_hash", "0" * 64),
            ("unit", "mm2"),
            ("request_id", "0" * 64),
        ):
            with (
                self.subTest(field=field),
                self.assertRaisesRegex(ValueError, "mismatch"),
            ):
                validate_response(self.candidate, {**response, field: value})
        for override, reason in (
            ({"unit": "mm2"}, "unit_mismatch"),
            ({"quantity": "resource_proxy", "unit": "score"}, "quantity_mismatch"),
            ({"constraints_hash": "1" * 64}, "constraints_hash_mismatch"),
            ({"baseline_hash": "b" * 64}, "baseline_mismatch"),
        ):
            with self.subTest(override=override):
                candidate = self.request("b", **override)
                self.assertEqual(
                    compare_to_baseline(
                        candidate,
                        self.success(candidate, 80),
                        self.base,
                        self.success(self.base, 100),
                    )["reason"],
                    reason,
                )
        self.assertEqual(
            compare_to_baseline(
                self.candidate,
                response,
                self.base,
                self.success(self.base, 100, tool={"name": "fixture", "version": "2"}),
            )["reason"],
            "tool_mismatch",
        )
