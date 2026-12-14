"""Exercise feedback from real resource exceptions through ask/tell."""

from contextlib import redirect_stdout
from copy import deepcopy
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from benchmark.matf_arch.resource import inspect_kernel, score
from ispopt.explore.cli import main
from ispopt.explore.matf import Matf


def map_node(name, inputs, body, **fields):
    return {
        "id": name,
        "bits": 10,
        "inputs": [{"source": source} for source in inputs],
        "body": body,
        **fields,
    }


def original():
    return {
        "version": 1,
        "nodes": [
            map_node(
                "c1", ["current", "reference"], "return (p[0]+p[1]+1)/2;", level=1
            ),
            map_node("a", ["c1"], "return p[0];"),
            map_node("b", ["c1"], "return p[0];"),
            map_node("out", ["a", "b"], "return (p[0]+p[1]+1)/2;"),
        ],
        "output": "out",
    }


class ResourceFixture(Matf):
    """Use real graph validation/Clang/score on small graphs, with stub IQ."""

    def identity(self):
        return {"round_regression_fixture": 1}

    def baseline(self):
        graph = self.normalize(original())
        return graph, self.evaluate(graph)

    def evaluate(self, graph):
        resource = score(graph, width=64, height=48)
        return {
            "passes": True,
            "exact": True,
            "cost": resource["total"],
            "error": {"mae": 0, "p99": 0, "max": 0},
            "diagnostics": {"resource": resource},
        }


class MatfFeedback(unittest.TestCase):
    def test_third_round_exposes_two_real_compile_and_layout_failures(self):
        with tempfile.TemporaryDirectory() as root:
            run = Path(root) / "run"
            proposals = Path(root) / "proposals.json"
            with patch(
                "ispopt.explore.cli.task_adapter", return_value=ResourceFixture()
            ):
                self.call("init", run)
                first = self.call("ask", run)
                rules = first["context"]["objective"]["cost_model"]["rules"]
                self.assertIn(
                    "exactly one effective physical raster consumer",
                    rules["layout"]["line"],
                )
                self.assertIn("recompute", rules["layout"]["inline"].lower())
                self.assertIn(
                    "llvm.usub.sat",
                    first["context"]["objective"]["graph"]["rules"]["optimized_llvm"],
                )
                self.submit(run, proposals, original(), original())
                self.call("ask", run)
                line = original()
                line["nodes"][0]["storage"] = "line"
                sat = original()
                sat["nodes"][-1]["body"] = (
                    "int a=p[0]&1023; int b=p[1]&1023; return a>b ? a-b : 0;"
                )
                second = self.submit(run, proposals, line, sat)
                self.assertEqual(
                    [row["status"] for row in second["attempts"]], ["error", "error"]
                )
                third = self.call("ask", run)
                parents = {row["parent"] for row in third["plan"]["slots"]}
                self.assertNotIn("c003", parents)
                self.assertNotIn("c004", parents)
                history = {
                    row["id"]: row
                    for row in third["plan"]["evidence"]["selected_history"]
                }
                layout = history["c003"]
                self.assertIn(
                    "line cache c1 needs exactly one raster consumer", layout["reason"]
                )
                self.assertEqual(
                    layout["failure_guidance"]["locations"][0]["node"], "c1"
                )
                self.assertEqual(
                    {
                        n["node"]
                        for n in layout["failure_guidance"]["declared_consumer_paths"]
                    },
                    {"a", "b"},
                )
                self.assertIn(
                    "Use frame for shared data", layout["failure_guidance"]["advice"]
                )
                lowering = history["c004"]
                self.assertIn("llvm.usub.sat.i32", lowering["reason"])
                self.assertEqual(
                    lowering["failure_guidance"]["locations"][0]["node"], "out"
                )
                self.assertIn(
                    "a-b",
                    lowering["failure_guidance"]["locations"][0]["source_excerpt"],
                )
                self.assertIn("d & ~(d >> 31)", lowering["failure_guidance"]["advice"])
                self.assertEqual(self.call("status", run)["attempted_slots"], 4)
                self.assertEqual(third, self.call("ask", run))
                seed = (run / ".holdout.seed").read_text()
                self.assertNotIn(seed, json.dumps(third))
                self.assertFalse((run / "audit.json").exists())

    def test_documented_signed_mask_lowers_without_unsupported_intrinsic(self):
        body = "int a=p[0]&1023; int b=p[1]&1023; int d=a-b; return d & ~(d >> 31);"
        reads, _, _ = inspect_kernel(body, 0, 2)
        self.assertEqual(reads, {0, 1})

    @staticmethod
    def call(*args):
        with redirect_stdout(io.StringIO()) as out:
            code = main([str(a) for a in args])
        if code != 0:
            raise AssertionError(f"{args[0]} failed with exit code {code}")
        return json.loads(out.getvalue())

    def submit(self, run, path, *graphs):
        path.write_text(
            json.dumps(
                {
                    "candidates": [
                        {
                            "parent": "original",
                            "hypothesis": "check compiler failure evidence",
                            "graph": deepcopy(graph),
                        }
                        for graph in graphs
                    ]
                }
            )
        )
        return self.call("tell", run, path)
