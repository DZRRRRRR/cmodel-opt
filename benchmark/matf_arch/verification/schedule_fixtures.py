"""Synthetic graph fixtures for independent execution and cost audits."""

from collections import Counter
from copy import deepcopy
import json

import numpy as np

from benchmark.matf_arch.graph import Evaluation, Executable
from benchmark.matf_arch.resource import score


def graph():
    return {
        "version": 1, "output": "result",
        "nodes": [
            {"id": "coarse", "level": 1, "bits": 10, "storage": "frame",
             "inputs": [{"source": "current"}, {"source": "reference"}],
             "body": "return (p[0] + p[1]) >> 1;"},
            {"id": "result", "bits": 10,
             "inputs": [{"source": "coarse", "dy": -1}, {"source": "current"}, {"source": "coarse", "dy": 1}],
             "body": "return (p[0] + 2*p[1] + p[2]) >> 2;"},
        ],
    }


class Trace(Evaluation):
    def __init__(self, *args):
        super().__init__(*args)
        self.node_points = Counter()

    def calculate(self, node, y, x):
        self.node_points[node["id"]] += y.size
        return super().calculate(node, y, x)


def run(spec, current, reference):
    with Executable(spec) as model:
        trace = Trace(model, current, reference, {})
        result = trace.frame(spec["output"])
    hardware = score(spec)
    selected = {
        "total": hardware["total"], "components": hardware["components"],
        "cycles_per_frame_proxy": hardware["cycles_per_frame_proxy"],
        "peak_logical_cache_bits": hardware["peak_logical_cache_bits"],
        "active_layout": hardware["active_layout"], "execution_points": dict(trace.node_points),
    }
    return result, selected


def test():
    y, x = np.indices((27, 37))
    current = 360 + 3*x + 5*y
    reference = ((19*x + 23*y) % 311) + 120
    results = {}
    baseline, baseline_report = run(graph(), current, reference)
    results["frame"] = baseline_report
    for policy in ("line", "inline"):
        spec = graph()
        spec["nodes"][0]["storage"] = policy
        output, details = run(spec, current, reference)
        assert np.array_equal(baseline, output), policy
        results[policy] = details
    assert results["line"]["peak_logical_cache_bits"] < results["frame"]["peak_logical_cache_bits"]
    assert results["inline"]["peak_logical_cache_bits"] == 0
    assert results["inline"]["execution_points"]["coarse"] > results["frame"]["execution_points"]["coarse"]
    well_formed_dead = graph()
    dead = deepcopy(well_formed_dead["nodes"][0])
    dead["id"] = "dead"
    dead["bits"] = 32
    well_formed_dead["nodes"].insert(0, dead)
    well_formed_dead["nodes"][-1]["inputs"].append({"source": "dead"})
    output, details = run(well_formed_dead, current, reference)
    assert np.array_equal(baseline, output)
    assert details["total"] == baseline_report["total"]
    assert "dead" not in details["active_layout"]
    results["dead_port"] = details

    shared = graph()
    shared["nodes"][0]["storage"] = "line"
    shared["nodes"].insert(1, {
        "id": "secondary", "bits": 10, "inputs": [{"source": "coarse"}], "body": "return p[0];",
    })
    shared["nodes"][-1]["inputs"][2] = {"source": "secondary"}
    try:
        score(shared)
    except ValueError as exc:
        assert "needs exactly one raster consumer" in str(exc)
        results["shared_line_rejected"] = True
    else:
        raise AssertionError("shared line cache silently accepted")

    small_word = graph()
    small_word["nodes"][0]["bits"] = 3
    try:
        run(small_word, current, reference)
    except ValueError as exc:
        assert "outside declared" in str(exc)
        results["declared_range_overflow_rejected"] = True
    else:
        raise AssertionError("narrow cache overflow silently accepted")

    changed = graph()
    changed["nodes"][0]["level"] = 2
    output, details = run(changed, current, reference)
    assert not np.array_equal(baseline, output)
    assert details["total"] != baseline_report["total"]
    results["coarser_topology"] = {**details, "changed_fixture_pixels": int(np.count_nonzero(baseline != output))}
    return results


if __name__ == "__main__":
    print(json.dumps(test(), indent=2))
