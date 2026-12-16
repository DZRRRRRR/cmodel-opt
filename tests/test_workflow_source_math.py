"""Static source-math tests with synthetic DAGs and local dot arithmetic."""

from copy import deepcopy
import json
import unittest

from ispopt.workflow.source_math import source_math


def node(name, source, offsets, body, *, level=0, bits=16, signed=False):
    return {
        "id": name,
        "kind": "map",
        "body": body,
        "level": level,
        "bits": bits,
        "signed": signed,
        "inputs": [{"source": source, "dy": y, "dx": x} for y, x in offsets],
    }


def graph(*nodes):
    return {"version": 1, "nodes": list(nodes), "output": nodes[-1]["id"]}


def objective(*planes, bounds=(0, 1023)):
    return {
        "graph": {
            "input_frames": list(planes),
            "input_ranges": {name: list(bounds) for name in planes},
        },
    }


def gaussian_axes(first, second, source, level=1):
    coefficients = "p[0] + 4*p[1] + 6*p[2] + 4*p[3] + p[4]"
    horizontal = node(
        first,
        source,
        [(0, x) for x in range(-2, 3)],
        f"return {coefficients};",
        bits=14,
        level=level - 1,
    )
    vertical = node(
        second,
        first,
        [(y, 0) for y in range(-2, 3)],
        f"return ({coefficients} + 128)/256;",
        bits=10,
        level=level,
    )
    return horizontal, vertical


class SourceMathTests(unittest.TestCase):
    def test_exact_rank_one_with_integer_factors_and_canonical_cost(self):
        offsets = [(y, x) for y in (-1, 0, 1) for x in (-2, 0, 2)]
        weights = [2, 4, 2, 6, 12, 6, 2, 4, 2]
        dut = node(
            "stencil",
            "data",
            offsets,
            "return ("
            + " + ".join(f"{w}*p[{i}]" for i, w in enumerate(weights))
            + " + 32) >> 6;",
            bits=10,
        )
        result = source_math(graph(dut), objective("data"))
        self.assertEqual(result["status"], "observed")
        item = result["items"][0]
        self.assertEqual(item["kind"], "separable_kernel")
        self.assertEqual(
            item["rounding"], {"method": "right_shift", "divisor": 64, "bias": 32}
        )
        axes = {axis["axis"]: dict(axis["taps"]) for axis in item["axes"]}
        self.assertEqual(
            [axes["y"][y] * axes["x"][x] for y, x in offsets],
            weights,
        )
        self.assertEqual(item["symmetry"], {"y_center_twice": 0, "x_center_twice": 0})
        self.assertTrue(item["int32_accumulators_fit"])
        self.assertEqual(
            item["range"]["status"], "fits_under_declared_ranges_and_int32_model"
        )
        self.assertEqual(
            item["cost_model"]["direct_per_output"],
            {"adds": 8, "constant_multiplies": 9},
        )
        self.assertEqual(
            item["cost_model"]["separated_per_output_at_one_reused_intermediate"][
                "adds"
            ],
            4,
        )
        self.assertNotIn(dut["body"], json.dumps(result))

    def test_signed_integer_factorization_replicates_offset_coefficients(self):
        offsets = [(-2, -3), (-2, 2), (1, -3), (1, 2)]
        dut = node(
            "phase",
            "data",
            offsets,
            "return -6*p[0] + 10*p[1] + 9*p[2] - 15*p[3];",
            bits=15,
            signed=True,
        )
        item = source_math(graph(dut), objective("data", bounds=(-31, 31)))["items"][0]
        axes = {axis["axis"]: dict(axis["taps"]) for axis in item["axes"]}
        self.assertEqual(
            [axes["y"][y] * axes["x"][x] for y, x in offsets], [-6, 10, 9, -15]
        )

    def test_nonseparable_and_duplicate_ports(self):
        dut = node(
            "filter",
            "data",
            [(-1, -1), (-1, 1), (1, -1), (1, 1), (1, 1)],
            "return (p[0] + 2*p[1] + 3*p[2] + 4*p[3] + p[4])/2;",
        )
        item = source_math(graph(dut), objective("data"))["items"][0]
        self.assertEqual(item["kind"], "linear_kernel")
        self.assertEqual(
            item["kernel"], [[-1, -1, 1], [-1, 1, 2], [1, -1, 3], [1, 1, 5]]
        )
        self.assertEqual(
            item["rounding"], {"method": "truncating_division", "divisor": 2, "bias": 0}
        )

    def test_already_separated_dual_paths_and_early_rounding_witness(self):
        a = gaussian_axes("temp_a", "small_a", "data_a")
        b = gaussian_axes("temp_b", "small_b", "data_b")
        out = node("out", "small_a", [(0, 0), (0, 0)], "return p[0] - p[1];", level=1)
        out["inputs"][1]["source"] = "small_b"
        result = source_math(graph(*a, *b, out), objective("data_a", "data_b"))
        self.assertEqual(len(result["items"]), 1)
        item = result["items"][0]
        self.assertEqual(item["kind"], "already_separated")
        self.assertEqual(item["source_and_stage_levels"], [0, 0, 1])
        self.assertEqual(
            item["same_shape_peers"],
            [
                {
                    "node": "small_b",
                    "upstream": "temp_b",
                    "source": "data_b",
                }
            ],
        )
        self.assertIn("preserve_per_edge_cross_scale_mapping", item["obligations"])
        self.assertEqual(item["intermediate_range"]["output"]["minimum_bits"], 14)
        self.assertEqual(
            item["axes"][0]["symmetric_preadd"]["constant_multiplies_saved_per_dot"], 1
        )
        witness = item["rounding_witness"]
        horizontal = dict(item["axes"][0]["taps"])
        vertical = dict(item["axes"][1]["taps"])
        x, y = witness["replacement_axis_offsets"]
        self.assertEqual(witness["background"], 0)
        partial = horizontal[x] * witness["replacement"]
        self.assertEqual(
            witness["original_result"], (vertical[y] * partial + 128) // 256
        )
        self.assertEqual(
            witness["alternative_result"],
            (vertical[y] * ((partial + 8) // 16) + 8) // 16,
        )
        self.assertNotEqual(witness["original_result"], witness["alternative_result"])

    def test_existing_midstage_rounding_is_preserved(self):
        a = node("first", "data", [(0, 0), (0, 1)], "return (p[0]+p[1])/2;", bits=5)
        b = node("last", "first", [(0, 0), (1, 0)], "return p[0]+p[1];", bits=6)
        item = source_math(graph(a, b), objective("data", bounds=(0, 31)))["items"][0]
        self.assertEqual(item["kind"], "intermediate_rounding")
        self.assertEqual(item["intermediate_rounding"]["divisor"], 2)
        self.assertNotIn("rounding_witness", item)
        # With unit outer weights, two odd rows can distinguish these formulas,
        # but this bounded search only considers a single changed sample.
        # A doubled outer weight produces a distinguishable one-sample patch.
        b["body"] = "return 2*p[0]+2*p[1];"
        witness = source_math(graph(a, b), objective("data", bounds=(0, 15)))["items"][
            0
        ]["rounding_witness"]
        self.assertEqual(witness["alternative"], "defer_existing_first_rounding")
        self.assertEqual(
            (witness["original_result"], witness["alternative_result"]), (0, 1)
        )

    def test_small_source_range_needed_for_storage_and_overflow_conditions(self):
        dut = node(
            "sum",
            "data",
            [(0, 0), (0, 1)],
            "return (2147483647*p[0] + p[1] - 2147483647*p[0] + 2*p[0])/2;",
            bits=2,
        )
        item = source_math(graph(dut), objective("data", bounds=(0, 3)))["items"][0]
        self.assertEqual(item["range"]["status"], "ast_int32_bound_unproven")
        dut["body"] = "return p[0] + p[1];"
        item = source_math(graph(dut), objective("data", bounds=(0, 3)))["items"][0]
        self.assertEqual(item["range"]["status"], "output_format_bound_unproven")
        item = source_math(graph(dut), {})["items"][0]
        self.assertEqual(item["range"]["status"], "source_range_required")

    def test_c_precedence_undefined_shifts_and_unsupported_syntax(self):
        bodies = [
            "return p[0] + p[1]/2;",
            "return p[0] + p[1] >> 31;",
            "return (p[0] - p[1]) >> 1;",
            "return (p[0] + p[1]) / 0;",
            "return (p[0] + p[1]) / 02;",
            "return (p[0] + p[1]) / 2147483648;",
            "return (p[0] + p[-1]) / 2;",
            "return (p[0] + p[09]) / 2;",
            "return (p[0] + p[9]) / 2;",
            "return p[0] + p[t];",
            "return p[0] * p[1];",
            "return p[0] ? p[0] : p[1];",
            "return p[0]++ + p[1];",
            "return p[0] + p[1]; // trailing syntax",
            "return (unsigned)p[0] + p[1];",
            "return p[0] + p[1]; return p[1];",
            "return p[0] + (p[1]/2);",
            "return " + "(" * 500 + "p[0]" + ")" * 500 + " + p[1];",
        ]
        for body in bodies:
            with self.subTest(body=body[:64]):
                dut = node("op", "data", [(0, 0), (0, 1)], body)
                self.assertEqual(
                    source_math(graph(dut), objective("data"))["items"], []
                )
        for body in [
            "return ((p[0] + p[1]) / 2);",
            "return p[0] + p[1] >> 1;",
            "return (p[0] + p[1]) / 2;",
            "return (p[0] + p[1]) / ((2));",
        ]:
            with self.subTest(body=body):
                dut = node("op", "data", [(0, 0), (0, 1)], body)
                self.assertEqual(
                    source_math(graph(dut), objective("data"))["status"], "observed"
                )

    def test_invalid_dag_and_unsupported_reads_do_not_emit_findings(self):
        dut = node("op", "data", [(0, 0), (0, 1)], "return p[0] + p[1];")
        external = objective("data")
        cycle = deepcopy(dut)
        cycle["inputs"][1]["source"] = "op"
        self.assertEqual(
            source_math(graph(cycle), external)["coverage"]["active_nodes"], 0
        )
        dynamic = deepcopy(dut)
        dynamic["inputs"][1] = {"coord": "phase_x"}
        self.assertEqual(source_math(graph(dynamic), external)["items"], [])
        unknown = deepcopy(dut)
        unknown["inputs"][1]["border"] = "wrap"
        self.assertEqual(source_math(graph(unknown), external)["items"], [])
        unreachable = node("unused", "data", [(0, 0), (0, 1)], "return p[0] + p[1];")
        self.assertEqual(
            source_math(graph(unreachable, dut), external)["coverage"]["active_nodes"],
            1,
        )

    def test_findings_cap_and_unknown_dialect(self):
        helpers = [
            node(f"n{i}", "data", [(0, 0), (0, 1)], "return p[0] + p[1];")
            for i in range(6)
        ]
        out = node("out", "data", [(0, 0)], "return t;")
        out["inputs"] = [{"source": helper["id"]} for helper in helpers]
        result = source_math(graph(*helpers, out), objective("data"))
        self.assertEqual(len(result["items"]), 4)
        self.assertEqual(result["coverage"]["omitted_findings"], 2)
        self.assertEqual(
            source_math({"nodes": [out], "output": "out"}, None)["status"],
            "unavailable",
        )


if __name__ == "__main__":
    unittest.main()
