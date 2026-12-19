"""Validate local source references with synthetic graphs and bounded inputs."""

import unittest

from ispopt.workflow.oracle import assess_source


def graph(body, *, ports=None):
    node = {"id": "point", "body": body}
    if ports is not None:
        node["inputs"] = ports
    return {"output": "point", "nodes": [node]}


def claim(reference, *, alternative="0", tolerance=0, **variables):
    return {
        "variables": variables,
        "reference": reference,
        "alternative": alternative,
        "tolerance": tolerance,
    }


class SourceOracleTests(unittest.TestCase):
    def test_theory_reference_requires_valid_source_format(self):
        original = graph("return p[0];", ports=["input"])
        original["nodes"][0].update(kind="map", bits=1, signed=False)
        bindings = {"x": "p[0]"}
        valid = assess_source(original, "point", bindings, claim("x", x=[0, 1]))
        self.assertEqual(valid["status"], "source_exhaustive")
        invalid = assess_source(original, "point", bindings, claim("x", x=[0, 2]))
        self.assertEqual(invalid, {"status": "declared_subproblem", "check": None})

    def test_minimal_output_fixture_independently_checks_only_reference(self):
        result = assess_source(
            graph("return p[0];"),
            "point",
            {"x": "p[0]"},
            claim("x", alternative="x + 1", x=[0, 3]),
        )
        self.assertEqual(
            result,
            {
                "status": "source_exhaustive",
                "check": {
                    "status": "exhaustive_domain",
                    "checked": 4,
                    "domain_size": 4,
                    "max_error": 0,
                    "witness": None,
                },
            },
        )

        mismatch = assess_source(
            graph("return p[0];"),
            "point",
            {"x": "p[0]"},
            claim("x + 1", alternative="x + 1", tolerance=20, x=[0, 3]),
        )
        self.assertEqual(mismatch["status"], "reference_mismatch")
        self.assertEqual(
            mismatch["check"]["witness"],
            {
                "inputs": {"x": 0},
                "reference": 0,
                "alternative": 1,
                "error": 1,
            },
        )

    def test_source_can_prove_independence_from_an_unused_bound_port(self):
        original = graph("return p[0];", ports=["first", "unused"])
        bindings = {"x": "p[0]", "y": "p[1]"}
        exact = claim("x", x=[0, 3], y=[0, 3])
        wrong = claim("x+y", x=[0, 3], y=[0, 3])
        self.assertEqual(
            assess_source(original, "point", bindings, exact)["status"],
            "source_exhaustive",
        )
        self.assertEqual(
            assess_source(original, "point", bindings, wrong)["status"],
            "reference_mismatch",
        )

    def test_rounding_bias_and_binding_order_are_recovered_from_source(self):
        original = graph("return (p[1]+2)/4-(p[0]+2)/4;\n", ports=["first", "second"])
        bindings = {"y": "p[1]", "x": "p[0]"}
        result = assess_source(
            original,
            "point",
            bindings,
            claim(
                "(y + 2) // 4 - (x + 2) // 4",
                x=[0, 63],
                y=[0, 63],
            ),
        )
        self.assertEqual(result["status"], "source_exhaustive")
        self.assertEqual(result["check"]["checked"], 4096)
        mismatch = assess_source(
            original,
            "point",
            bindings,
            claim(
                "(y + 1) // 4 - (x + 1) // 4",
                x=[0, 63],
                y=[0, 63],
            ),
        )
        self.assertEqual(mismatch["status"], "reference_mismatch")
        witness = mismatch["check"]["witness"]
        x, y = witness["inputs"]["x"], witness["inputs"]["y"]
        self.assertEqual(witness["reference"], (y + 2) // 4 - (x + 2) // 4)
        self.assertEqual(witness["alternative"], (y + 1) // 4 - (x + 1) // 4)

    def test_c_division_truncates_and_preserves_multiplicative_precedence(self):
        original = graph("return p[0] / 4 * 2 + p[0] * 3 / 4;")
        bindings = {"x": "p[0]"}
        exact = claim("trunc_div(x, 4) * 2 + trunc_div(x * 3, 4)", x=[-8, 8])
        floors = claim("x // 4 * 2 + x * 3 // 4", x=[-8, 8])
        self.assertEqual(
            assess_source(original, "point", bindings, exact)["status"],
            "source_exhaustive",
        )
        wrong = assess_source(original, "point", bindings, floors)
        self.assertEqual(wrong["status"], "reference_mismatch")
        self.assertEqual(wrong["check"]["max_error"], 3)

    def test_c_signed_remainder_differs_from_floor_remainder(self):
        original = graph("return p[0] % 4;")
        bindings = {"x": "p[0]"}
        exact = claim("x - trunc_div(x, 4) * 4", x=[-8, 8])
        result = assess_source(original, "point", bindings, exact)
        self.assertEqual(result["status"], "source_exhaustive")
        wrong = assess_source(original, "point", bindings, claim("x % 4", x=[-8, 8]))
        self.assertEqual(wrong["status"], "reference_mismatch")
        self.assertEqual(wrong["check"]["max_error"], 4)

    def test_shift_and_bitwise_precedence_matches_c_on_the_supported_subset(self):
        original = graph("return p[0] >> 1 + 1 & 3 + 4;")
        bindings = {"x": "p[0]"}
        exact = claim("(x >> (1 + 1)) & (3 + 4)", x=[0, 63])
        result = assess_source(original, "point", bindings, exact)
        self.assertEqual(result["status"], "source_exhaustive")
        comparison = graph("return p[0] & 3 == 0;")
        self.assertEqual(
            assess_source(comparison, "point", bindings, exact)["status"],
            "declared_subproblem",
        )

    def test_large_domain_keeps_the_sampled_status_and_budget(self):
        result = assess_source(
            graph("return p[0] + p[1];"),
            "point",
            {"x": "p[0]", "y": "p[1]"},
            claim("x + y", x=[-32768, 32767], y=[-32768, 32767]),
        )
        self.assertEqual(
            result,
            {
                "status": "source_sampled",
                "check": {
                    "status": "sampled_domain",
                    "checked": 4096,
                    "domain_size": 2**32,
                    "max_error": 0,
                    "witness": None,
                },
            },
        )

    def test_missing_bindings_abstract_bindings_and_unsupported_bodies_are_declared(
        self,
    ):
        cases = (
            ("return p[0];", {"x": "pre-rounded sum"}),
            ("return p[1];", {"x": "p[0]"}),
            ("return clamp(p[0]);", {"x": "p[0]"}),
            ("int a=p[0]; return a;", {"x": "p[0]"}),
            ("return p[t];", {"x": "p[0]"}),
            ("return p[1];", {"x": "p[1]"}),
            ("return p[0] + 010;", {"x": "p[0]"}),
            ("return p[00];", {"x": "p[0]"}),
            ("return p[0]++1;", {"x": "p[0]"}),
            ("return p[0] // 4;", {"x": "p[0]"}),
            ("return p[0]; return p[0];", {"x": "p[0]"}),
        )
        for source, bindings in cases:
            with self.subTest(source=source, bindings=bindings):
                self.assertEqual(
                    assess_source(
                        graph(source, ports=["first"]),
                        "point",
                        bindings,
                        claim("x", x=[0, 3]),
                    ),
                    {"status": "declared_subproblem", "check": None},
                )
        self.assertEqual(
            assess_source(
                graph("return p[0] + p[1];"),
                "point",
                {"x": "p[0]", "y": "p[0]"},
                claim("x + y", x=[0, 3], y=[0, 3]),
            )["status"],
            "declared_subproblem",
        )

    def test_int32_safety_precedes_comparison_even_if_the_final_value_fits(self):
        for source in (
            "return (p[0] + 2147483647) - 2147483647;",
            "return -(-2147483647 - 1) * p[0];",
            "return p[0] >> 1;",
            "return p[0] << 32;",
            "return p[0] / (p[0] - 1);",
            "return (-2147483647 - 1) % -1 + p[0];",
        ):
            with self.subTest(source=source):
                self.assertEqual(
                    assess_source(
                        graph(source),
                        "point",
                        {"x": "p[0]"},
                        claim("x", x=[-2, 2]),
                    ),
                    {"status": "declared_subproblem", "check": None},
                )
        original = graph("return (p[0] + 3) >> 1;")
        result = assess_source(
            original, "point", {"x": "p[0]"}, claim("(x + 3) // 2", x=[-2, 2])
        )
        self.assertEqual(result["status"], "source_exhaustive")

    def test_requires_original_read_path_including_for_accepted_upstream_nodes(self):
        original = {
            "version": 1,
            "output": "out",
            "nodes": [
                {"id": "live", "body": "return 2 * p[0];"},
                {"id": "unused", "body": "return p[0];"},
                {"id": "disconnected", "body": "return p[0];"},
                {
                    "id": "out",
                    "inputs": ["live", {"source": "unused"}],
                    "body": "return p[0];",
                },
            ],
        }
        bindings = {"x": "p[0]"}
        expected = claim("2*x", x=[0, 3])
        self.assertEqual(
            assess_source(original, "live", bindings, expected)["status"],
            "source_exhaustive",
        )
        for node_id in ("unused", "disconnected", "missing"):
            with (
                self.subTest(node_id=node_id),
                self.assertRaisesRegex(ValueError, "active original"),
            ):
                assess_source(original, node_id, bindings, expected)


if __name__ == "__main__":
    unittest.main()
