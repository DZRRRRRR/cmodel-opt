"""Scripted engineering readings for the offline lead-research CLI demo."""

BASELINE = "return p[0];"
FIRST_BODY = "return (p[0] / 2) * 2 + p[0] % 2;"
SECOND_BODY = "return p[0] & 3;"
COSTS = {BASELINE: 100, FIRST_BODY: 84, SECOND_BODY: 62}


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
        return {"fixture": "scripted-lead-demo-v1"}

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


def create(config, project):
    return SyntheticAdapter(project)
