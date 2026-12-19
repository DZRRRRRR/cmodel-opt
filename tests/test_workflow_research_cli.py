"""Read-only research CLI tests with synthetic graphs and aggregate traces."""

from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from ispopt.workflow import research_cli


GRAPH = {
    "version": 1,
    "nodes": [
        {
            "id": "join",
            "kind": "map",
            "level": 0,
            "bits": 10,
            "signed": False,
            "inputs": ["current", "reference"],
            "body": "/* SOURCE_TEXT_SHOULD_NOT_LEAVE */ return p[0];",
        }
    ],
    "output": "join",
}
TRACE = {
    "version": 1,
    "columns": ["center", "local_context", "original_output"],
    "rows": [[11, 7, 151], [11, 8, 159], [12, 7, 151], [12, 8, 159]],
}
OBJECTIVE = {"information_columns": TRACE["columns"], "quality_limits": {"max": 4}}


def write(path, data):
    path.write_text(json.dumps(data), encoding="utf-8")
    return str(path)


def invoke(*args):
    out, err = StringIO(), StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = research_cli.main(list(args))
    return code, out.getvalue(), err.getvalue()


class ResearchCliTests(unittest.TestCase):
    def test_matf_static_preset_matches_known_public_structure(self):
        code, stdout, stderr = invoke("--matf", "--format", "json")
        self.assertEqual((0, ""), (code, stderr))
        report = json.loads(stdout)
        self.assertFalse(report["measured_evaluation"])
        self.assertFalse(report["equivalence_proven"])
        self.assertIsNone(report["information_study"])
        self.assertEqual([0, 1023], report["input_contract"]["ranges"]["current"])
        found = report["source_math"]["items"][0]
        self.assertEqual("already_separated", found["kind"])
        self.assertEqual(14, found["intermediate_range"]["output"]["minimum_bits"])
        self.assertEqual(0, found["rounding_witness"]["original_result"])
        self.assertEqual(1, found["rounding_witness"]["alternative_result"])
        self.assertIn("absolute", {item["node"] for item in report["junctions"]})
        capabilities = report["capabilities"]
        self.assertEqual(capabilities["alias_limit"], 12)
        self.assertEqual(capabilities["sample_limit"], 4096)
        measured = {node["node"]: node for node in capabilities["nodes"]}
        for prefix in ("c", "r"):
            pair = measured[f"{prefix}2_horizontal"]["incoming"][0]
            self.assertEqual(pair["source"], f"{prefix}1")
            self.assertEqual(pair["independent_boundary_dimensions"], 9)
            self.assertEqual(pair["status"], "structurally_available")
        self.assertEqual(measured["cut"]["reference_syntax"], "unsupported")
        self.assertEqual(measured["cut"]["next_evidence"], "whole_graph")
        self.assertNotIn("original.json", stdout)
        self.assertNotIn("return ", stdout)

    def test_supplied_trace_is_aggregated_and_default_markdown_is_chinese(self):
        with tempfile.TemporaryDirectory() as root:
            folder = Path(root)
            arguments = (
                "--graph",
                write(folder / "private_graph.json", GRAPH),
                "--trace",
                write(folder / "private_trace.json", TRACE),
                "--objective",
                write(folder / "private_objective.json", OBJECTIVE),
            )
            code, stdout, stderr = invoke(*arguments, "--format", "json")
            markdown_code, markdown, markdown_error = invoke(*arguments)
            self.assertEqual(3, len(list(folder.iterdir())))
        self.assertEqual((0, ""), (code, stderr))
        self.assertEqual((0, ""), (markdown_code, markdown_error))
        raw = json.loads(stdout)
        self.assertEqual("inferred", raw["input_contract"]["declarations"])
        self.assertEqual("join", raw["junctions"][0]["node"])
        study = raw["information_study"]
        self.assertEqual("observed", study["status"])
        self.assertEqual(["center", "local_context"], study["columns"])
        self.assertEqual([1], study["exact"]["minimal"][0]["columns"])
        self.assertEqual(4, study["exact"]["conflict"]["minimum_worst_case_error"])
        self.assertEqual([], study["bounded"]["minimal"][0]["columns"])
        self.assertNotIn("rows", study)
        for value in (stdout, markdown):
            self.assertNotIn("SOURCE_TEXT_SHOULD_NOT_LEAVE", value)
            self.assertNotIn("private_graph.json", value)
            self.assertNotIn("151", value)
        self.assertIn("单例桶", markdown)
        self.assertIn("最坏整数误差至少 4", markdown)
        self.assertIn("有界候选", markdown)
        self.assertIn("局部干预可测能力", markdown)
        self.assertIn("`join`。参考语法受限", markdown)
        self.assertIn("执行前还须验证", markdown)

    def test_trace_requires_frozen_ordered_columns(self):
        with tempfile.TemporaryDirectory() as root:
            folder = Path(root)
            graph = write(folder / "graph.json", GRAPH)
            trace = write(folder / "trace.json", TRACE)
            objective = write(
                folder / "objective.json",
                {
                    "information_columns": [
                        "local_context",
                        "center",
                        "original_output",
                    ],
                },
            )
            for optional in ((), ("--objective", objective)):
                code, stdout, stderr = invoke(
                    "--graph", graph, "--trace", trace, *optional
                )
                self.assertEqual((2, ""), (code, stdout))
                self.assertIn("information_columns", stderr)
                self.assertNotIn(root, stderr)

    def test_invalid_json_and_bad_topology_are_rejected_without_echoing_inputs(self):
        with tempfile.TemporaryDirectory() as root:
            folder = Path(root)
            malformed = folder / "secret_graph.json"
            for content in (
                '{"version":1,"version":1}',
                '{"version": 1e999}',
                '{"x":"' + "x" * research_cli._GRAPH_BYTES + '"}',
                '{"x":' + "[" * 2000 + "1" + "]" * 2000 + "}",
            ):
                malformed.write_text(content, encoding="utf-8")
                code, stdout, stderr = invoke("--graph", str(malformed))
                self.assertEqual((2, ""), (code, stdout))
                self.assertTrue(stderr)
                self.assertNotIn("secret_graph.json", stderr)
            bad = {
                **GRAPH,
                "output": "later",
                "nodes": [
                    {"id": "join", "inputs": ["later"]},
                    {"id": "later", "inputs": ["join"]},
                ],
            }
            code, stdout, stderr = invoke("--graph", write(malformed, bad))
            self.assertEqual((2, ""), (code, stdout))
            self.assertIn("拓扑", stderr)

    def test_state_interface_compares_unrestricted_codes_with_contiguous_bins(self):
        fixture = {
            "version": 1,
            "columns": ["guide_delta", "current", "original_output"],
            "rows": [
                [x, y, y + 9 * (abs(x) < 2)]
                for x in range(-3, 4)
                for y in (64, 96, 128)
            ],
        }
        objective = {
            "information_columns": fixture["columns"],
            "quality_limits": {"max": 5},
        }
        with tempfile.TemporaryDirectory() as root:
            folder = Path(root)
            arguments = (
                "--graph",
                write(folder / "graph.json", GRAPH),
                "--trace",
                write(folder / "trace.json", fixture),
                "--objective",
                write(folder / "objective.json", objective),
            )
            code, stdout, stderr = invoke(*arguments, "--format", "json")
            markdown_code, markdown, markdown_error = invoke(*arguments)
        self.assertEqual((0, ""), (code, stderr))
        self.assertEqual((0, ""), (markdown_code, markdown_error))
        study = json.loads(stdout)["information_study"]
        interfaces = study["state_interfaces"]
        self.assertLessEqual(len(interfaces["exact"]), 2)
        interface = next(item for item in interfaces["exact"] if item["encoded"] == [0])
        self.assertEqual([1], interface["retained"])
        self.assertEqual(2, interface["clique_lower_bound"])
        self.assertEqual(2, interface["coloring_upper_bound"])
        self.assertEqual(3, interface["interval_state_minimum"])
        self.assertEqual(
            (21, 12), (interface["tested_pairs"], interface["incompatible_pairs"])
        )
        self.assertEqual([], interfaces["bounded"])
        self.assertIn("编码端 X 为 `guide_delta`，下游保留端 Y 为 `current`", markdown)
        self.assertIn("样本内任意编码所需状态数下界为 2，上界为 2", markdown)
        self.assertIn("连续区间，最少需要 3 段", markdown)
        self.assertIn("可比较对为 21 / 21，其中 12 对", markdown)
        self.assertIn("未在同一上下文同现的 X 对不能用来确认可合并", markdown)

    def test_invalid_trace_refuses_to_print_reports_or_echo_private_rows(self):
        with tempfile.TemporaryDirectory() as root:
            folder = Path(root)
            graph = write(folder / "graph.json", GRAPH)
            objective = write(folder / "objective.json", OBJECTIVE)
            for changes in (
                {"version": True},
                {"rows": [[11, 7, "PRIVATE_TRACE_VALUE"]]},
                {"rows": [[11, 7, 2**31]]},
                {"rows": [[11, 7]]},
                {"rows": TRACE["rows"] * 129},
            ):
                with self.subTest(fields=tuple(changes)):
                    trace = write(folder / "secret_trace.json", {**TRACE, **changes})
                    code, stdout, stderr = invoke(
                        "--graph", graph, "--trace", trace, "--objective", objective
                    )
                    self.assertEqual((2, ""), (code, stdout))
                    self.assertIn("轨迹格式或数值无效", stderr)
                    for forbidden in (root, "secret_trace.json", "PRIVATE_TRACE_VALUE"):
                        self.assertNotIn(forbidden, stderr)

    def test_stdlib_only_trace_path_in_fresh_process(self):
        program = """
import sys
from ispopt.workflow.research_cli import main
result = main(sys.argv[1:])
blocked = ("numpy", "benchmark", "ispopt.explore.matf", "ispopt.workflow.worker",
           "ispopt.explore.provider")
assert not any(module == root or module.startswith(root + ".")
               for module in sys.modules for root in blocked)
raise SystemExit(result)
"""
        with tempfile.TemporaryDirectory() as root:
            folder = Path(root)
            result = subprocess.run(
                [
                    sys.executable,
                    "-S",
                    "-c",
                    program,
                    "--graph",
                    write(folder / "graph.json", GRAPH),
                    "--objective",
                    write(folder / "objective.json", OBJECTIVE),
                    "--trace",
                    write(folder / "trace.json", TRACE),
                ],
                capture_output=True,
                text=True,
                timeout=10,
            )
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertIn("轨迹内精确候选", result.stdout)


if __name__ == "__main__":
    unittest.main()
