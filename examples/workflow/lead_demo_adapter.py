"""Scripted engineering readings for the offline lead-research CLI demo."""

from copy import deepcopy

BASELINE = "return (p[1] + 2) / 4 - (p[0] + 2) / 4;"
FIRST_BODY = "return (p[1] - p[0] + ((p[0] + 2) & 3) + 64) / 4 - 16;"
SECOND_BODY = (
    "int n = p[1] - p[0] + ((p[0] + 2) & 3); return n / 4 - (n < 0 && n % 4 != 0);"
)
COSTS = {BASELINE: 100, FIRST_BODY: 84, SECOND_BODY: 62}

V4_ORIGINAL = "RESEARCH_V4_SYNTHETIC_ORIGINAL"
V4_GRAPH = {
    "version": 1,
    "output": "point",
    "nodes": [
        {
            "id": "gain",
            "kind": "map",
            "level": 0,
            "bits": 8,
            "signed": False,
            "inputs": [{"source": "x", "dx": 0, "dy": 0}],
            "body": "return 3*p[0];",
        },
        {
            "id": "phase",
            "kind": "map",
            "level": 0,
            "bits": 6,
            "signed": False,
            "inputs": [{"source": "gain", "dx": 0, "dy": 0}],
            "body": "return (p[0]+1)/4;",
        },
        {
            "id": "point",
            "kind": "map",
            "level": 0,
            "bits": 8,
            "signed": False,
            "inputs": [
                {"source": "phase", "dx": 0, "dy": 0},
                {"source": "y", "dx": 0, "dy": 0},
            ],
            "body": "return (2*p[0]+p[1])/2;",
        },
    ],
}
V4_VARIANTS = {
    "control-1": ("phase", "return (1+p[0])/4;", 93),
    "control-2": ("gain", "return p[0]+p[0]+p[0];", 88),
    "paired-control": ("phase", "return (p[0]+2-1)/4;", 82),
    "mismatch": ("gain", "return (p[0]<<1)+p[0];", 85),
    "match": ("point", "return p[0]+p[1]/2;", 62),
}


def graph(body):
    return {"version": 1, "output": "point", "nodes": [{"id": "point", "body": body}]}


class SyntheticAdapter:
    name = "lead-research-synthetic"
    objective = {
        "graph": {"entry": "candidate(p, t)"},
        "quality_limits": {"mae": 0, "p99": 0, "max": 0},
        "cost_model": {"unit": "adapter-cost-proxy"},
        "audit_sample_unit": "samples",
    }

    def __init__(self, project):
        self.holdout = project / "holdout.txt"

    def identity(self):
        return {"fixture": "scripted-lead-demo-v2"}

    def normalize(self, candidate):
        return candidate

    def baseline(self):
        original = graph(BASELINE)
        return original, self.evaluate(original)

    def evaluate(self, candidate):
        cost = COSTS[candidate["nodes"][0]["body"]]
        return {
            "passes": True,
            "exact": True,
            "cost": cost,
            "error": {"mae": 0, "p99": 0, "max": 0},
            "diagnostics": {"resource_components": {"logic": cost}},
        }

    def audit(self, candidate, seed):
        if (
            not isinstance(seed, int)
            or self.holdout.read_text() != "LEAD_SYNTHETIC_AUDIT"
        ):
            raise ValueError("synthetic audit did not receive its fixture")
        return self.evaluate(candidate), 4


def v4_graph(variant=None):
    graph = deepcopy(V4_GRAPH)
    if variant is not None:
        if variant == "match":
            graph = v4_graph("paired-control")
        name, body, _ = V4_VARIANTS[variant]
        next(node for node in graph["nodes"] if node["id"] == name)["body"] = body
    return graph


class ResearchV4Adapter(SyntheticAdapter):
    name = "research-v4-synthetic"
    objective = {
        **SyntheticAdapter.objective,
        "graph": {
            "input_frames": ["x", "y"],
            "input_ranges": {"x": [0, 15], "y": [0, 15]},
        },
    }

    def identity(self):
        return {"fixture": "scripted-research-v4-dag"}

    def baseline(self):
        original = v4_graph()
        return original, self.evaluate(original)

    def evaluate(self, candidate):
        if candidate == V4_GRAPH:
            cost = 100
        else:
            cost = next(
                (
                    row[2]
                    for variant, row in V4_VARIANTS.items()
                    if candidate == v4_graph(variant)
                ),
                None,
            )
            if cost is None:
                raise ValueError("outside the fixed research-v4 fixture")
        return {
            "passes": True,
            "exact": True,
            "cost": cost,
            "error": {"mae": 0, "p99": 0, "max": 0},
            "diagnostics": {
                "resource_components": {"logic": cost - 25, "memory": 15, "traffic": 10}
            },
        }


def create(config, project):
    if (project / "original.txt").read_text(encoding="utf-8") == V4_ORIGINAL:
        return ResearchV4Adapter(project)
    return SyntheticAdapter(project)
