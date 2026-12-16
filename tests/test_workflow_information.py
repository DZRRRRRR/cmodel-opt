"""Pure mathematics cross-checks for sample-only representation studies."""

from itertools import combinations, product
import json
from math import inf, nan
import unittest

from ispopt.workflow.information import information_study


def brute_force(trace, tolerance):
    """Enumerate integer representatives per bucket, independently of extrema theory."""
    width = len(trace[0]) - 1
    thresholds = {}
    for size in range(width + 1):
        for subset in combinations(range(width), size):
            buckets = {}
            for row in trace:
                buckets.setdefault(tuple(row[column] for column in subset), []).append(
                    row[-1]
                )
            thresholds[subset] = max(
                min(
                    max(abs(prediction - target) for target in bucket)
                    for prediction in range(-2, 3)
                )
                for bucket in buckets.values()
            )
    passing = {subset for subset, error in thresholds.items() if error <= tolerance}
    return {
        subset: thresholds[subset]
        for subset in passing
        if not any(set(smaller) < set(subset) for smaller in passing)
    }


def reported(track):
    return {
        tuple(item["columns"]): item["minimum_worst_case_error"]
        for item in track["minimal"]
    }


class InformationStudyTests(unittest.TestCase):
    def test_exhaustive_small_integer_traces_against_independent_oracle(self):
        pool = tuple(product(range(2), range(2), (-2, 0, 2)))
        for rows in combinations(pool, 3):
            trace = [list(row) for row in rows]
            value = information_study(trace, max_error=1)
            exact, bounded = brute_force(trace, 0), brute_force(trace, 1)
            self.assertEqual(reported(value["exact"]), exact, trace)
            self.assertEqual(reported(value["bounded"]), bounded, trace)
            self.assertEqual(value["coverage"]["subsets_examined"], 4)

    def test_full_signal_collision_is_a_sample_refutation_even_for_negative_outputs(
        self,
    ):
        value = information_study(
            [[1001, -999, -20_000], [1001, -999, -19_993], [-1003, 553, 7171]],
            max_error=3.99,
        )
        self.assertEqual(value["exact"]["minimal_count"], 0)
        self.assertEqual(value["bounded"]["minimal_count"], 0)
        self.assertEqual(value["bounded"]["max_error"], 3)
        expected = {
            "columns": [0, 1],
            "output_gap": 7,
            "minimum_worst_case_error": 4,
            "distinguishing_columns": [],
        }
        self.assertEqual(value["exact"]["conflict"], expected)
        self.assertEqual(value["bounded"]["conflict"], expected)
        encoding = json.dumps(value, sort_keys=True)
        for raw in ("1001", "-999", "-20000", "-19993", "-1003", "553", "7171"):
            self.assertNotIn(raw, encoding)

    def test_omitted_signal_distinguishes_a_synthetic_xor_collision(self):
        value = information_study(
            [[10, 21, -7], [10, 22, -2], [11, 21, -2], [11, 22, -7]], max_error=3
        )
        self.assertEqual(reported(value["exact"]), {(0, 1): 0})
        self.assertEqual(reported(value["bounded"]), {(): 3})
        self.assertIsNone(value["bounded"]["conflict"])
        self.assertEqual(
            value["exact"]["conflict"],
            {
                "columns": [0],
                "output_gap": 5,
                "minimum_worst_case_error": 3,
                "distinguishing_columns": [1],
            },
        )

    def test_redundancy_uses_inclusion_minimal_representations(self):
        trace = [[0, 100, 9, -3], [0, 100, 7, -3], [1, 200, 9, 5], [1, 200, 7, 5]]
        value = information_study(trace, max_error=0)
        self.assertEqual(reported(value["exact"]), {(0,): 0, (1,): 0})
        self.assertEqual(value["bounded"], value["exact"])
        self.assertEqual(value["coverage"]["one_to_one_columns"], [])
        self.assertEqual(value, information_study(trace[::-1], max_error=0))

    def test_distinguish_unique_column_sparsity_and_constant_prediction(self):
        value = information_study([[22, 37, 9], [23, 38, 20], [24, 39, 11]])
        self.assertEqual(value["coverage"]["one_to_one_columns"], [0, 1])
        self.assertIn("singleton_buckets_do_not_test_conflicts", value["limitations"])
        self.assertEqual(
            [row["largest_bucket"] for row in value["exact"]["minimal"]], [1, 1]
        )
        constant = information_study([[22, 9], [23, 9]])
        self.assertEqual(reported(constant["exact"]), {(): 0})
        self.assertIsNone(constant["exact"]["conflict"])

    def test_finite_output_in_large_minimal_antichain(self):
        trace = [[0] * 9]
        for features in combinations(range(8), 5):
            trace.append([int(i in features) for i in range(8)] + [2])
        value = information_study(trace, 0)
        self.assertEqual(value["coverage"]["subsets_examined"], 256)
        self.assertEqual(value["exact"]["minimal_count"], 70)
        self.assertEqual(len(value["exact"]["minimal"]), 8)
        self.assertTrue(
            all(len(row["columns"]) == 4 for row in value["exact"]["minimal"])
        )
        self.assertLess(len(json.dumps(value, separators=(",", ":"))), 3000)

    def test_fail_closed_on_invalid_shape_type_and_value(self):
        bad = (
            None,
            (),
            [],
            [[1]],
            [[1, 2], [3]],
            [[1, 2], (1, 2)],
            [[True, 2]],
            [[1, False]],
            [[1.0, 2]],
            [["1", 2]],
            [[1, 2**31]],
            [[-(2**31) - 1, 1]],
            [[0] * 10],
            [[0, 0]] * 513,
        )
        for trace in bad:
            with self.subTest(trace=str(trace)[:30]):
                value = information_study(trace, 0)
                self.assertEqual(value["status"], "unavailable")
                self.assertEqual(value["reason"], "invalid_trace")
                self.assertIsNone(value["exact"])
                self.assertIsNone(value["bounded"])

    def test_invalid_tolerance_does_not_disable_exact_track(self):
        for invalid in (-1, -1.0, True, "1", nan, inf, -inf):
            with self.subTest(invalid=invalid):
                value = information_study([[0, 1], [1, 2]], invalid)
                self.assertEqual(value["status"], "observed")
                self.assertIsNone(value["bounded"])
                self.assertEqual(reported(value["exact"]), {(0,): 0})
        value = information_study([[0, -(2**31)], [0, 2**31 - 1]], 2**50)
        self.assertEqual(value["exact"]["conflict"]["minimum_worst_case_error"], 2**31)
        self.assertEqual(reported(value["bounded"]), {(): 2**31})


if __name__ == "__main__":
    unittest.main()
