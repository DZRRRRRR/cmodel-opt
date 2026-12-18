"""Tests of reference distinguishability and decoder consistency."""

import json
import unittest

from ispopt.workflow.distinguish import analyze_representation
from ispopt.workflow.theory_check import check_claim


def claim(reference, alternative, *, tolerance=0, **variables):
    return {
        "reference": reference,
        "alternative": alternative,
        "tolerance": tolerance,
        "variables": variables,
    }


class DistinguishTests(unittest.TestCase):
    def test_rounded_difference_requires_two_low_bits(self):
        formula = claim(
            "(y + 2) // 4 - (x + 2) // 4",
            "(y - x + 2) // 4",
            x=[0, 63],
            y=[0, 63],
        )
        result = analyze_representation(formula, ["y - x"])
        self.assertEqual(json.loads(json.dumps(result)), result)
        self.assertEqual(result["status"], "information_loss")
        self.assertEqual(result["scope"], "exhaustive_domain")
        self.assertEqual(result["checked"], 4096)
        self.assertEqual(result["buckets"], 127)
        self.assertGreater(result["ambiguous_buckets"], 0)
        self.assertEqual(result["minimum_worst_error"], 1)
        self.assertIsNone(result["decoder_violation"])
        self.assertEqual(
            result["repairs"],
            [{"variable": "x", "low_bits": 2}, {"variable": "y", "low_bits": 2}],
        )
        witness = result["witness"]
        for side in ("left", "right"):
            values = witness[side]
            x, y = values["inputs"]["x"], values["inputs"]["y"]
            self.assertEqual(witness["signals"], [y - x])
            self.assertEqual(values["reference"], (y + 2) // 4 - (x + 2) // 4)
        self.assertEqual(
            witness["right"]["reference"] - witness["left"]["reference"], 1
        )
        self.assertEqual(
            analyze_representation(formula, ["y - x", "x & 1"])["status"],
            "information_loss",
        )
        repaired = analyze_representation(formula, ["y - x", "x & 3"])
        self.assertEqual(repaired["status"], "no_conflict_observed")
        self.assertEqual(repaired["ambiguous_buckets"], 0)
        self.assertIsNone(repaired["witness"])
        self.assertEqual(repaired["repairs"], [])

    def test_tolerance_applies_to_integer_decoder_bound(self):
        formula = claim("x", "2", tolerance=2, x=[0, 3])
        result = analyze_representation(formula, ["0"])
        self.assertEqual(result["minimum_worst_error"], 2)
        self.assertEqual(result["status"], "no_conflict_observed")
        self.assertEqual(result["ambiguous_buckets"], 1)
        self.assertEqual(
            result["witness"],
            {
                "left": {"inputs": {"x": 0}, "reference": 0},
                "right": {"inputs": {"x": 3}, "reference": 3},
                "signals": [0],
            },
        )
        formula["tolerance"] = 1
        self.assertEqual(
            analyze_representation(formula, ["0"])["status"], "information_loss"
        )

    def test_negative_inputs_and_decoder_leakage(self):
        formula = claim("x & 3", "y", x=[-5, 0], y=[-2, -1])
        result = analyze_representation(formula, ["x & 1"])
        self.assertEqual(result["repairs"], [{"variable": "x", "low_bits": 2}])
        witness = result["decoder_violation"]
        self.assertEqual(
            witness,
            {
                "left": {"inputs": {"x": -5, "y": -2}, "alternative": -2},
                "right": {"inputs": {"x": -5, "y": -1}, "alternative": -1},
                "signals": [1],
            },
        )
        result = analyze_representation(formula, ["x & 3"])
        self.assertEqual(result["status"], "no_conflict_observed")
        self.assertIsNotNone(result["decoder_violation"])

    def test_sampling_agrees_with_formula_checker(self):
        formula = claim("x", "0", x=[-32768, 32767])
        result = analyze_representation(formula, ["0"])
        formula_result = check_claim(formula)
        self.assertEqual(result["scope"], "sampled_domain")
        self.assertEqual(result["checked"], formula_result["checked"])
        self.assertEqual(result["domain_size"], formula_result["domain_size"])
        self.assertEqual(result["minimum_worst_error"], 32768)
        self.assertEqual(result["repairs"], [{"variable": "x", "low_bits": 16}])
        self.assertEqual(result, analyze_representation(formula, ["0"]))

    def test_missing_signals_and_unsupported_syntax(self):
        formula = claim("x", "0", x=[0, 3])
        for signals in (None, [], "x", ["x"] * 5, ["x.__class__"], ["y"], [True]):
            with self.subTest(signals=signals), self.assertRaises(ValueError):
                analyze_representation(formula, signals)

    def test_division_safety_is_checked_for_signals_in_both_scopes(self):
        for high in (1, 32767):
            with (
                self.subTest(high=high),
                self.assertRaisesRegex(ValueError, "zero divisor"),
            ):
                analyze_representation(claim("x", "0", x=[-1, high]), ["1 // x"])


if __name__ == "__main__":
    unittest.main()
