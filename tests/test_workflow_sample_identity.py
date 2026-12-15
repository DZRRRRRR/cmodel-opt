"""Sample-identity tests on small, synthetic frame byte strings."""

import unittest

from examples.workflow.sample_identity import sample_set_hash


class SampleIdentityTests(unittest.TestCase):
    def test_outer_order_is_ignored_and_iterators_are_supported(self):
        samples = [(b"one", b"two"), (b"three",)]
        digest = sample_set_hash(samples)
        self.assertRegex(digest, r"^[a-f0-9]{64}$")
        self.assertEqual(
            digest, sample_set_hash(iter(sample) for sample in reversed(samples))
        )

    def test_frame_order_multiplicity_and_boundaries_are_significant(self):
        anchor = sample_set_hash([[b"a", b"bc"]])
        for changed in (
            [[b"bc", b"a"]],
            [[b"ab", b"c"]],
            [[b"abc"]],
            [[b"a"], [b"bc"]],
            [[b"a", b"bc"], [b"a", b"bc"]],
        ):
            with self.subTest(changed=changed):
                self.assertNotEqual(anchor, sample_set_hash(changed))
        self.assertEqual(
            sample_set_hash([[b"a"], [b"b"], [b"a"]]),
            sample_set_hash([[b"b"], [b"a"], [b"a"]]),
        )

    def test_empty_input_or_records_are_rejected(self):
        for samples in ([], [()], [[b""]]):
            with self.subTest(samples=samples), self.assertRaises(ValueError):
                sample_set_hash(samples)

    def test_wrong_input_shapes_are_rejected(self):
        for samples in (
            None,
            b"one frame",
            [b"one frame"],
            ["text instead of frames"],
            [[1]],
            [[bytearray(b"frame")]],
            [[memoryview(b"frame")]],
            [{b"unordered"}],
            {b"unordered": b"mapping"},
        ):
            with self.subTest(samples=samples), self.assertRaises(TypeError):
                sample_set_hash(samples)


if __name__ == "__main__":
    unittest.main()
