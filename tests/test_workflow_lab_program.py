"""Exercise the bounded lab interpreter with synthetic integer rows."""

from copy import deepcopy
import unittest

from ispopt.workflow import lab_program


class LabProgramTests(unittest.TestCase):
    def test_branching_lists_and_signed_fixed_point(self):
        source = """scratch = [0, 0, 0, 0]
for i in range(4):
    scratch[i] = x * (i + 1)
    scratch[i] += y
result = 0
for i in range(4):
    if 0 <= scratch[i] < 8 and not (x == 0):
        result += scratch[i]
    else:
        result += trunc_div(scratch[i], 4)
"""
        rows = [{"x": 2, "y": -1}, {"x": -2, "y": -1}, {"x": 0, "y": 1}]
        backup = deepcopy(rows)
        self.assertEqual(lab_program.evaluate(source, rows), [16, -4, 0])
        self.assertEqual(rows, backup)

    def test_short_circuit_and_comparison_results_are_integer(self):
        source = """if x != 0 and 100 // x > 0:
    result = x < y < 10
else:
    result = 1 or 1 // x
"""
        self.assertEqual(
            lab_program.evaluate(source, [{"x": 0, "y": 4}, {"x": 3, "y": 2}]), [1, 0]
        )

    def test_all_aliases_integer_boundary_and_rounding(self):
        rows = [{alias: value for value, alias in enumerate("xyzwuvst")}]
        self.assertEqual(lab_program.evaluate("result = x+y+z+w+u+v+s+t", rows), [28])
        self.assertEqual(
            lab_program.evaluate("result = -9223372036854775808", [{}]), [-(1 << 63)]
        )
        self.assertEqual(
            lab_program.evaluate(
                "result = 100 * trunc_div(x,y) + 10 * (x//y) + x%y", [{"x": -7, "y": 2}]
            ),
            [-339],
        )

    def test_small_program_runs_on_full_batch(self):
        source = """acc = 0
for tap in range(8):
    acc += (x + tap) >> 1
result = acc
"""
        rows = [{"x": value} for value in range(4096)]
        self.assertEqual(
            lab_program.evaluate(source, rows),
            [sum((value + tap) >> 1 for tap in range(8)) for value in range(4096)],
        )

    def test_never_reads_unapproved_syntax_or_uses_host_execution(self):
        programs = [
            "import os\nresult = 0",
            "result = getattr(x, 'real')",
            "result = x.real",
            "result = open('/fixture').read()",
            "result = __import__('os').getcwd()",
            "result = eval('1')",
            "result = (lambda: 3)()",
            "result = [i for i in range(8)]",
            "result = f'{x}'",
            "result = (hidden := x)",
            "result = 1**x",
            "result = 1 / x",
            "result = abs(x=x)",
            "def engage():\n    return 1\nresult = engage()",
            "while x:\n    x -= 1\nresult = x",
            "for i in range(x):\n    result = i",
            "for i in range(33):\n    result = i",
            "for i in range(1):\n    result = 1\nelse:\n    result = 0",
            "for i in range(1):\n    break\nresult = 0",
            "if x:\n    result = 1\nelse:\n    import os",
            "x = 0\nresult = 1",
            "x += 1\nresult = 1",
            "x[0] = 1\nresult = 1",
            "for x in range(0):\n    result = 0",
            "range = 0\nresult = 1",
            "result = 1; hidden = True",
        ]
        for program in programs:
            with self.subTest(program=program), self.assertRaises(ValueError):
                lab_program.evaluate(program, [{"x": 1}])

    def test_bounded_input_and_program_shape(self):
        invalid_rows = [
            [],
            [{}] * 4097,
            [{"x": True}],
            [{"x": 1.0}],
            [{"x": 2**63}],
            [{"x": 1}, {"y": 2}],
            [{"secret_name": 1}],
            [{3: 1}],
            ({"x": 1},),
        ]
        for rows in invalid_rows:
            with (
                self.subTest(sample_type=type(rows).__name__),
                self.assertRaises(ValueError),
            ):
                lab_program.evaluate("result = 0", rows)
        programs = [
            "#" * lab_program.MAX_SOURCE + "\nresult = 0",
            "result = 1\n# café",
            "result = (" + "-(" * 33 + "1" + ")" * 34,
            "result = 0\n" + "scratch = 0\n" * 120,
            "a = [" + ",".join(["0"] * 17) + "]\nresult = 0",
            "acc = 0\nfor i in range(32):\n    for j in range(32):\n        acc += i+j\nresult = acc",
        ]
        for program in programs:
            with self.subTest(prefix=program[:40]), self.assertRaises(ValueError):
                lab_program.evaluate(program, [{}])

    def test_batch_limit_is_distinct_from_per_row_limit(self):
        source = "acc = 0\nfor i in range(28):\n    acc += x + i * 2\nresult = acc"
        self.assertEqual(lab_program.evaluate(source, [{"x": 1}]), [784])
        with self.assertRaisesRegex(ValueError, "batch step budget"):
            lab_program.evaluate(source, [{"x": 1}] * 4096)

    def test_runtime_failures_do_not_return_partial_results_or_echo_inputs(self):
        programs = [
            "result = x // (x - x) # source_marker",
            "result = 1 << 64 # source_marker",
            "result = 1 << -1 # source_marker",
            "result = 1 << 63 # source_marker",
            "result = abs(-9223372036854775808) # source_marker",
            "result = values[0] # source_marker",
            "values = [x]\nresult = values[-1] # source_marker",
            "values = [x]\nvalues[1] += 1\nresult = 0 # source_marker",
            "result = [x] # source_marker",
            "if x == 0:\n    result = 1 # source_marker",
            "if x == 0:\n    value = 1\nresult = value # source_marker",
        ]
        fixture_value = 123456789123
        for program in programs:
            with self.subTest(program=program):
                with self.assertRaises(ValueError) as error:
                    lab_program.evaluate(program, [{"x": 0}, {"x": fixture_value}])
                self.assertNotIn("source_marker", str(error.exception))
                self.assertNotIn(str(fixture_value), str(error.exception))

    def test_describe_mentions_result_and_limits(self):
        self.assertIn("result", lab_program.describe())
        self.assertIn(str(lab_program.MAX_SOURCE), lab_program.describe())
