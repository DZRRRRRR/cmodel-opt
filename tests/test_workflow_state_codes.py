"""Small exhaustive oracles for sample-only state encodings."""

from collections import defaultdict
from itertools import combinations, product
import random
import unittest

from ispopt.workflow.state_codes import analyze_cut


def _observations(rows, encoded, retained):
    result = defaultdict(lambda: defaultdict(list))
    for row in rows:
        x = tuple(row[index] for index in encoded)
        y = tuple(row[index] for index in retained)
        result[x][y].append(row[-1])
    return result


def _fits(mapping, observations, error):
    pooled = defaultdict(list)
    for x, code in zip(sorted(observations), mapping, strict=True):
        for context, values in observations[x].items():
            pooled[code, context].extend(values)
    return all(max(values) - min(values) <= 2 * error for values in pooled.values())


def _every_partition(size):
    # Restrict labels by first occurrence to enumerate each partition once.
    def extend(prefix, labels):
        if len(prefix) == size:
            yield tuple(prefix)
            return
        for label in range(labels + 1):
            yield from extend([*prefix, label], max(labels, label + 1))

    return extend([], 0)


def _oracle(rows, encoded, retained, error):
    observations = _observations(rows, encoded, retained)
    size = len(observations)
    if not _fits(range(size), observations, error):
        return None
    arbitrary = min(
        len(set(labels))
        for labels in _every_partition(size)
        if _fits(labels, observations, error)
    )
    contiguous = None
    if len(encoded) == 1:
        admissible = []
        for breaks in product((False, True), repeat=size - 1):
            labels = [0]
            for cut in breaks:
                labels.append(labels[-1] + cut)
            if _fits(labels, observations, error):
                admissible.append(labels[-1] + 1)
        contiguous = min(admissible)
    tested = incompatible = 0
    for x, x_next in combinations(observations, 2):
        shared = observations[x].keys() & observations[x_next].keys()
        tested += bool(shared)
        incompatible += any(
            abs(a - b) > 2 * error
            for context in shared
            for a in observations[x][context]
            for b in observations[x_next][context]
        )
    contexts = {y for group in observations.values() for y in group}
    return {
        "distinct_states": size,
        "contexts": len(contexts),
        "tested_pairs": tested,
        "incompatible_pairs": incompatible,
        "reused_states": sum(len(group) >= 2 for group in observations.values()),
        "chromatic": arbitrary,
        "contiguous": contiguous,
    }


class StateCodesTests(unittest.TestCase):
    def assert_matches_oracle(self, rows, encoded, retained, error):
        expected = _oracle(rows, encoded, retained, error)
        result = analyze_cut(rows, encoded, retained, error)
        if expected is None:
            self.assertIsNone(result)
            return
        self.assertIsNotNone(result)
        for metric in (
            "distinct_states",
            "contexts",
            "tested_pairs",
            "incompatible_pairs",
            "reused_states",
        ):
            self.assertEqual(expected[metric], result[metric], metric)
        self.assertEqual(encoded, result["encoded"])
        self.assertEqual(retained, result["retained"])
        self.assertEqual(error, result["max_error"])
        self.assertLessEqual(result["clique_lower_bound"], expected["chromatic"])
        self.assertLessEqual(expected["chromatic"], result["coloring_upper_bound"])
        self.assertLessEqual(
            result["coloring_upper_bound"], len(_observations(rows, encoded, retained))
        )
        self.assertGreaterEqual(result["clique_lower_bound"], 1)
        self.assertEqual(expected["contiguous"], result["interval_state_minimum"])

    def test_center_activation_requires_two_codes_but_three_contiguous_intervals(self):
        rows = [
            [x, y, y + 9 * (abs(x) < 2)] for x in range(-3, 4) for y in (64, 96, 128)
        ]
        for error in (0, 4, 5):
            self.assert_matches_oracle(rows, [0], [1], error)
        exact = analyze_cut(rows, [0], [1], 0)
        self.assertEqual(2, exact["clique_lower_bound"])
        self.assertEqual(2, exact["coloring_upper_bound"])
        self.assertEqual(3, exact["interval_state_minimum"])
        self.assertEqual(
            (21, 12, 7),
            (
                exact["tested_pairs"],
                exact["incompatible_pairs"],
                exact["reused_states"],
            ),
        )
        bounded = analyze_cut(rows, [0], [1], 5)
        self.assertEqual(1, bounded["interval_state_minimum"])

    def test_pair_graph_with_nontrivial_coloring_and_sparse_contexts(self):
        rows = []
        for x in range(5):
            rows.extend([[x, x, -6], [(x + 1) % 5, x, 5]])
        self.assert_matches_oracle(rows, [0], [1], 5)
        reading = analyze_cut(rows, [0], [1], 5)
        self.assertEqual(5, reading["tested_pairs"])
        self.assertEqual(5, reading["incompatible_pairs"])
        self.assertEqual(2, reading["clique_lower_bound"])
        self.assertGreaterEqual(reading["coloring_upper_bound"], 3)
        reversed_rows = list(reversed(rows))
        self.assertEqual(reading, analyze_cut(reversed_rows, [0], [1], 5))

    def test_signed_integer_boundary_and_same_state_infeasibility(self):
        rows = [[-2, -11, -4], [-2, -11, 0], [3, -11, 0]]
        self.assertIsNone(analyze_cut(rows, [0], [1], 1))
        self.assert_matches_oracle(rows, [0], [1], 2)
        result = analyze_cut(rows, [0], [1], 2)
        self.assertEqual(
            (0, 1), (result["incompatible_pairs"], result["interval_state_minimum"])
        )
        self.assert_matches_oracle([[-2, -4], [-2, 0], [2, 4]], [0], [], 2)

    def test_small_generated_tables_match_operational_oracle(self):
        rng = random.Random(53)
        universe = list(product(range(-2, 3), range(3)))
        for sample in range(54):
            pairs = rng.sample(universe, rng.randint(2, len(universe)))
            rows = [[x, (x + 1) % 2, y, rng.randint(-7, 7)] for x, y in pairs]
            if sample % 4 == 0:
                rows.append(rows[0][:-1] + [rows[0][-1] + rng.randint(0, 6)])
            error = rng.randrange(5)
            for encoded, retained in (([0], [2]), ([0, 1], [2]), ([0], [])):
                with self.subTest(
                    sample=sample, encoded=encoded, retained=retained, error=error
                ):
                    self.assert_matches_oracle(rows, encoded, retained, error)

    def test_bounds_validation_and_no_raw_state_outcomes_or_codes(self):
        valid = [[1, 2, 3_421_563], [6, 2, -465_958]]
        result = analyze_cut(valid, [0], [1], 0)
        self.assertEqual(
            {
                "encoded",
                "retained",
                "max_error",
                "distinct_states",
                "contexts",
                "tested_pairs",
                "incompatible_pairs",
                "clique_lower_bound",
                "coloring_upper_bound",
                "interval_state_minimum",
                "reused_states",
            },
            result.keys(),
        )
        self.assertEqual([0], result["encoded"])
        self.assertEqual([1], result["retained"])
        self.assertIsNotNone(analyze_cut([[1] * 9], list(range(8)), [], 2**31))
        invalid = (
            ([], [0], [], 0),
            ([[1]], [0], [], 0),
            ([[0] * 10], [0], [], 0),
            ([[0, 0]] * 513, [0], [], 0),
            ([[1, True]], [0], [], 0),
            ([[1, 2**31]], [0], [], 0),
            ([[1, 1], [2, 2, 2]], [0], [], 0),
            (valid, [], [], 0),
            (valid, "0", [], 0),
            (valid, [True], [], 0),
            (valid, [0, 0], [], 0),
            (valid, [0], [1, 1], 0),
            (valid, [0], [0], 0),
            (valid, [2], [], 0),
            (valid, [0], [-1], 0),
            (valid, [0], [], True),
            (valid, [0], [], -1),
            (valid, [0], [], 2**31 + 1),
        )
        for rows, encoded, retained, error in invalid:
            with self.subTest(encoded=encoded, retained=retained, error=error):
                self.assertIsNone(analyze_cut(rows, encoded, retained, error))


if __name__ == "__main__":
    unittest.main()
