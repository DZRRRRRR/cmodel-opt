"""Tests of the bounded local integer claim contract."""

import unittest

from ispopt.workflow.theory_check import check_claim, expression_contract


def claim(reference, alternative, *, tolerance=0, **variables):
    return {
        "reference": reference,
        "alternative": alternative,
        "tolerance": tolerance,
        "variables": variables,
    }


class TheoryCheckTests(unittest.TestCase):
    def test_two_bit_carry_restores_the_rounding_bias(self):
        reference = "(x + y + 2) >> 2"
        variables = {"x": [-17, 17], "y": [-17, 17]}
        broken = "((x + 2) >> 2) + ((y + 2) >> 2)"
        result = check_claim(claim(reference, broken, **variables))
        witness = result["witness"]
        x, y = witness["inputs"]["x"], witness["inputs"]["y"]
        self.assertEqual(result["status"], "counterexample")
        self.assertEqual(result["max_error"], 1)
        self.assertEqual(witness["reference"], (x + y + 2) >> 2)
        self.assertEqual(witness["alternative"], ((x + 2) >> 2) + ((y + 2) >> 2))
        self.assertEqual(witness["error"], 1)
        self.assertEqual(
            check_claim(claim(reference, broken, tolerance=1, **variables)),
            {
                "status": "exhaustive_domain",
                "checked": 1225,
                "domain_size": 1225,
                "max_error": 1,
                "witness": None,
            },
        )

        repaired = "(x >> 2) + (y >> 2) + (((x & 3) + (y & 3) + 2) >> 2)"
        self.assertEqual(
            check_claim(claim(reference, repaired, **variables)),
            {
                "status": "exhaustive_domain",
                "checked": 1225,
                "domain_size": 1225,
                "max_error": 0,
                "witness": None,
            },
        )

    def test_equal_visible_values_can_have_distinct_correct_outputs(self):
        paired_response = "((x + 1) >> 2) - ((y + 1) >> 2)"
        self.assertEqual(3 >> 2, 2 >> 2)
        self.assertEqual(
            check_claim(claim(paired_response, "0", x=[3, 3], y=[2, 2]))["witness"],
            {"inputs": {"x": 3, "y": 2}, "reference": 1, "alternative": 0, "error": 1},
        )

    def test_division_modes_are_distinct_and_support_negative_divisors(self):
        result = check_claim(claim("x // 4", "trunc_div(x, 4)", x=[-4, 4]))
        self.assertEqual(
            result["witness"],
            {
                "inputs": {"x": -3},
                "reference": -1,
                "alternative": 0,
                "error": 1,
            },
        )
        result = check_claim(claim("trunc_div(x, -4)", "-trunc_div(x, 4)", x=[-16, 16]))
        self.assertEqual(result["status"], "exhaustive_domain")
        self.assertEqual(result["max_error"], 0)
        self.assertEqual(
            check_claim(claim("x % -4", "x - (x // -4) * -4", x=[-16, 16]))[
                "max_error"
            ],
            0,
        )

    def test_large_domain_uses_fixed_budget_and_finds_inclusive_boundary(self):
        variables = {"x": [-32768, 32767], "y": [-32768, 32767]}
        edge = "max(0, 1 - abs(x - 32767) - abs(y + 32768))"
        result = check_claim(claim("0", edge, **variables))
        self.assertEqual(
            result, check_claim(claim("0", edge, **dict(reversed(variables.items()))))
        )
        self.assertEqual(
            result,
            {
                "status": "counterexample",
                "checked": 4096,
                "domain_size": 2**32,
                "max_error": 1,
                "witness": {
                    "inputs": {"x": 32767, "y": -32768},
                    "reference": 0,
                    "alternative": 1,
                    "error": 1,
                },
            },
        )

    def test_sampled_pass_is_not_an_exhaustive_claim(self):
        reference = (
            "max(0, 1 - abs(x - 1359) - abs(y + 1723) - abs(z - 271) - abs(w + 5012))"
        )
        large = dict.fromkeys("xyzw", [-32768, 32767])
        missed = {
            "x": [1359, 1359],
            "y": [-1723, -1723],
            "z": [271, 271],
            "w": [-5012, -5012],
        }
        self.assertEqual(
            check_claim(claim(reference, "0", **large)),
            {
                "status": "sampled_domain",
                "checked": 4096,
                "domain_size": 2**64,
                "max_error": 0,
                "witness": None,
            },
        )
        self.assertEqual(
            check_claim(claim(reference, "0", **missed))["status"], "counterexample"
        )
        self.assertIn("sampled pass covers only tested inputs", expression_contract())

    def test_interval_check_accepts_safe_cancellation_and_signed_limits(self):
        result = check_claim(
            claim(
                "min(9223372036854775807, 9223372036854775807 + (x - x))",
                "9223372036854775807 + (x ^ x)",
                x=[-32768, 32767],
            )
        )
        self.assertEqual(result["status"], "sampled_domain")
        self.assertEqual(result["max_error"], 0)
        result = check_claim(
            claim("-9223372036854775808", "9223372036854775807", x=[0, 0])
        )
        self.assertEqual(result["max_error"], 2**64 - 1)

    def test_rejects_domain_with_unsampled_undefined_point(self):
        with self.assertRaisesRegex(ValueError, "zero divisor"):
            check_claim(claim("0", "0 // (x - 1359)", x=[-32768, 32767]))
        with self.assertRaisesRegex(ValueError, "zero divisor"):
            check_claim(claim("7", "2 // x", x=[-1, 1]))
        with self.assertRaisesRegex(ValueError, "64-bit"):
            check_claim(claim("x", "(x * 9223372036854775807) * 0", x=[0, 2]))
        with self.assertRaisesRegex(ValueError, "shift count"):
            check_claim(claim("0", "1 << abs(x)", x=[-32768, 32767]))

    def test_rejects_invalid_claim_fields_and_empty_or_invalid_ranges(self):
        invalid = (
            claim("0", "0"),
            claim("0", "0", x=[2, 1]),
            claim("0", "0", x=[]),
            claim("0", "0", x=[-32769, 0]),
            claim("0", "0", x=[0, 32768]),
            claim("0", "0", x=[False, 1]),
            claim("0", "0", x=(0, 1)),
            claim("0", "0", private_source=[0, 1]),
            claim("0", "0", x=[0, 1], tolerance=-1),
            claim("0", "0", x=[0, 1], tolerance=2**64),
            claim("0", "0", x=[0, 1], tolerance=True),
            {**claim("0", "0", x=[0, 0]), "private_metadata": "text"},
        )
        for item in invalid:
            with self.subTest(item=item), self.assertRaises(ValueError):
                check_claim(item)

    def test_rejects_unsafe_expression_forms_without_echoing_text(self):
        invalid = (
            "True",
            "1e2",
            "-9223372036854775808e0",
            "x ** 2",
            "x / 2",
            "~x",
            "x and 0",
            "x > 0",
            "x[0]",
            "min(x)",
            "max(1, 2, 3, 4, 5)",
            "abs(*x)",
            "z",
            "__import__('private_source')",
            "x # private_source",
            "private_source +",
            "x" * 513,
            "-" * 21 + "x",
            "0" + " + x" * 25,
            "max(" + ",".join(["max(1,2,3,4)"] * 4) + "," + "0" + ")",
        )
        for source in invalid:
            with self.subTest(source=source), self.assertRaises(ValueError) as error:
                check_claim(claim(source, "0", x=[0, 0]))
            self.assertNotIn("private_source", str(error.exception))
            self.assertIsNone(error.exception.__context__)


if __name__ == "__main__":
    unittest.main()
