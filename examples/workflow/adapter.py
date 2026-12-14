"""Trusted point-kernel adapter with actual native execution and independent costing."""

from hashlib import sha256
import json
from math import ceil
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

import pycparser

from benchmark import resource
from ispopt import intcode


NATIVE_FLAGS = (
    "-std=c++17",
    "-O2",
    "-fsanitize=undefined",
    "-fno-sanitize-recover=all",
)
DRIVER = """
#include <iostream>
int main() {
    for (int sample; std::cin >> sample;) {
        const int p[] = {sample};
        std::cout << candidate(p, BLACK_LEVEL) << '\\n';
    }
}
"""


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def run(command, **kwargs):
    result = subprocess.run(
        command, capture_output=True, text=True, timeout=30, **kwargs
    )
    if result.returncode:
        detail = result.stderr.strip().splitlines()
        raise ValueError(
            f"tool {Path(command[0]).name} failed: {(detail or ['no diagnostic'])[0][:240]}"
        )
    return result.stdout


def pairs(data, upper):
    if (
        not isinstance(data, list)
        or not data
        or any(
            not isinstance(row, list)
            or len(row) != 2
            or any(type(x) is not int or not 0 <= x <= upper for x in row)
            for row in data
        )
    ):
        raise ValueError(
            "dataset must contain nonempty [input, golden output] pairs in the IQ domain"
        )
    if len({row[0] for row in data}) != len(data):
        raise ValueError("dataset inputs must be unique")
    return data


class PointAdapter:
    name = "point-black-gain"

    def __init__(self, assets):
        self.assets = assets
        self.compiler = shutil.which("clang++")
        if not self.compiler:
            raise ValueError("the point example needs clang++ on PATH")
        iq = load(assets["iq"])
        if set(iq) != {
            "black_level",
            "input_bits",
            "gain_numerator",
            "gain_denominator",
        } or any(type(value) is not int for value in iq.values()):
            raise ValueError("invalid point IQ")
        if (iq["input_bits"], iq["gain_numerator"], iq["gain_denominator"]) != (
            10,
            3,
            2,
        ):
            raise ValueError("this point example supports 10-bit input and gain 3/2")
        self.max_input = (1 << iq["input_bits"]) - 1
        self.black_level = iq["black_level"]
        if not 0 <= self.black_level <= self.max_input:
            raise ValueError("black level is outside the declared input range")
        self.limits = load(assets["quality"])
        if set(self.limits) != {"mae", "p99", "max"} or any(
            type(value) is not int or not 0 <= value <= self.max_input
            for value in self.limits.values()
        ):
            raise ValueError("invalid quality gates")
        self.train = pairs(load(assets["train"]), self.max_input)
        self.dev = pairs(load(assets["development"]), self.max_input)
        self.search_inputs = {sample for sample, _ in self.train + self.dev}
        if len(self.search_inputs) != len(self.train) + len(self.dev):
            raise ValueError("train and development fixtures overlap")
        self.objective = {
            "description": "Reduce the point kernel cost while preserving black subtraction, gain and output saturation.",
            "audit_sample_unit": "samples",
            "graph": {
                "shape": "one node named point; patch only its integer C body",
                "entry": "candidate(p, t)",
                "p": "one 10-bit sample",
                "t": "black level from IQ",
            },
            "iq": iq,
            "quality_limits": self.limits,
            "cost_model": {
                "unit": resource.UNIT,
                "granularity": "one compiled point kernel",
            },
        }

    def identity(self):
        return {
            "compiler": run([self.compiler, "--version"]).strip(),
            "native_flags": list(NATIVE_FLAGS),
            "parser_version": pycparser.__version__,
            "runtime": list(sys.version_info[:3]),
            "tool_sha256": {
                "lowerer": sha256(Path(intcode.__file__).read_bytes()).hexdigest(),
                "area_implementation": sha256(
                    Path(resource.__file__).read_bytes()
                ).hexdigest(),
            },
        }

    def _original(self):
        body = self.assets["original"].read_text(encoding="utf-8")
        # The restricted parser accepts C bodies without comments. Keep the source
        # itself human-readable and remove the leading owner-authored comment.
        body = "\n".join(
            line for line in body.splitlines() if not line.lstrip().startswith("//")
        )
        return {
            "version": 1,
            "output": "point",
            "nodes": [{"id": "point", "body": body}],
        }

    def normalize(self, graph):
        if (
            not isinstance(graph, dict)
            or set(graph) != {"version", "output", "nodes"}
            or type(graph["version"]) is not int
            or graph["version"] != 1
            or graph["output"] != "point"
            or not isinstance(graph["nodes"], list)
            or len(graph["nodes"]) != 1
        ):
            raise ValueError("expected a version-1 point graph with one node")
        node = graph["nodes"][0]
        if (
            not isinstance(node, dict)
            or set(node) != {"id", "body"}
            or node["id"] != "point"
            or not isinstance(node["body"], str)
            or not 1 <= len(node["body"]) <= 3000
        ):
            raise ValueError("expected one point node with a restricted integer C body")
        body = node["body"].strip()
        intcode.compile_body(body, 1, 1)
        return {
            "version": 1,
            "output": "point",
            "nodes": [{"id": "point", "body": body}],
        }

    def _run_pixels(self, header, data):
        # Launch a child so sanitizer failures abort just this evaluation.
        with TemporaryDirectory(prefix="ispopt-point-") as directory:
            executable = str(Path(directory) / "point-eval")
            code = header + f"\n#define BLACK_LEVEL {self.black_level}\n" + DRIVER
            run(
                [self.compiler, *NATIVE_FLAGS, "-x", "c++", "-", "-o", executable],
                input=code,
            )
            samples = "".join(f"{sample}\n" for sample, _ in data)
            outputs = [
                int(value) for value in run([executable], input=samples).splitlines()
            ]
        if len(outputs) != len(data) or any(
            not 0 <= value <= self.max_input for value in outputs
        ):
            raise ValueError("native output is outside the declared sample interface")
        return outputs

    def _measure(self, graph, data):
        graph = self.normalize(graph)
        header, _ = intcode.compile_body(graph["nodes"][0]["body"], 1, 1)
        outputs = self._run_pixels(header, data)
        request = {
            "header": header,
            "entry": "candidate",
            "threshold": self.black_level,
        }
        measured = json.loads(
            run(
                [
                    sys.executable,
                    str(self.assets["area_tool"]),
                    "--resource-tool",
                    str(Path(resource.__file__).resolve()),
                ],
                input=json.dumps(request),
                env={
                    **os.environ,
                    "PATH": str(Path(self.compiler).parent)
                    + os.pathsep
                    + os.environ.get("PATH", ""),
                },
            )
        )
        if measured.get("unit") != resource.UNIT:
            raise ValueError("independent area tool returned an unexpected unit")
        errors = sorted(
            abs(out - pair[1]) for out, pair in zip(outputs, data, strict=True)
        )
        error = {
            "mae": sum(errors) / len(errors),
            "p99": errors[ceil(0.99 * (len(errors) - 1))],
            "max": errors[-1],
        }
        margins = [
            {
                "measure": key,
                "observed": value,
                "limit": self.limits[key],
                "margin": self.limits[key] - value,
            }
            for key, value in error.items()
        ]
        failed = [gate for gate in margins if gate["margin"] < 0]
        components = {
            op: measured["breakdown"][op] * weight
            for op, weight in resource.WEIGHTS.items()
            if measured["breakdown"][op] and weight
        }
        components["boundary_interface"] = measured["breakdown"]["boundary_interface"]
        return {
            "passes": not failed,
            "exact": error["max"] == 0,
            "cost": measured["total"],
            "error": error,
            "diagnostics": {
                "quality_failures": failed,
                "quality_margins": margins,
                "resource_components": {"logic": sum(components.values())},
                "weighted_llvm_operation_costs": components,
            },
        }

    def baseline(self):
        graph = self.normalize(self._original())
        header, _ = intcode.compile_body(graph["nodes"][0]["body"], 1, 1)
        if self._run_pixels(header, self.train) != [
            expected for _, expected in self.train
        ]:
            raise ValueError("the training golden disagrees with the trusted original")
        return graph, self.evaluate(graph)

    def evaluate(self, graph):
        return self._measure(graph, self.dev)

    def audit(self, graph, seed):
        generator = runpy.run_path(str(self.assets["holdout"]))["samples"]
        data = pairs(
            generator(seed, self.max_input, self.search_inputs, self.black_level),
            self.max_input,
        )
        if self.search_inputs.intersection(sample for sample, _ in data):
            raise ValueError("audit generator produced a search input")
        return self._measure(self._original() if graph is None else graph, data), len(
            data
        )


def create_adapter(config, project_dir):
    assets = config["assets"]
    return PointAdapter(
        {
            key: project_dir / assets[key]
            for key in (
                "original",
                "iq",
                "train",
                "development",
                "holdout",
                "quality",
                "area_tool",
            )
        }
    )
