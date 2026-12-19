"""Exercise local original-graph interventions with synthetic integer inputs."""

from copy import deepcopy
import json
import unittest

from ispopt.workflow import intervention


def graph():
    return {
        "version": 1,
        "output": "out",
        "nodes": [
            {"id": "gain", "inputs": ["input"], "body": "return 3*p[0];"},
            {"id": "bias", "inputs": [{"source": "gain"}], "body": "return p[0]+1;"},
            {
                "id": "out",
                "inputs": ["bias", "input"],
                "body": "return p[0]+p[1];",
                "bits": 8,
                "signed": True,
            },
        ],
    }


def spec():
    return {
        "nodes": ["gain", "bias", "out"],
        "observe": "out",
        "intervene": "gain",
        "bindings": {"x": [{"node": "gain", "port": 0}, {"node": "out", "port": 1}]},
        "variables": {"x": [0, 7]},
        "change": {"kind": "fix", "value": 0},
        "model": {"baseline": "4*x+1", "effect": "-3*x", "tolerance": 0},
    }


class InterventionTests(unittest.TestCase):
    def test_original_three_node_chain_and_sign_of_effect(self):
        original, proposal = graph(), spec()
        backup = deepcopy((original, proposal))
        result = intervention.run(original, proposal)
        self.assertEqual((original, proposal), backup)
        self.assertEqual(result["status"], "supported")
        self.assertEqual(result["units"], "observe_node_integer_units")
        self.assertEqual(result["source"], "graph_exhaustive")
        self.assertEqual(result["checked"], 8)
        self.assertEqual(result["modeling"]["checked"], 6)
        self.assertEqual(result["challenge"]["checked"], 2)
        self.assertEqual(result["challenge"]["max_effect_error"], 0)
        self.assertEqual(result["challenge"]["direction"]["increased"], 0)
        self.assertEqual(result["violations"], 0)
        json.dumps(intervention.schema())
        json.dumps(result)

    def test_replacement_mask_and_the_original_does_not_use_the_model(self):
        original, proposal = graph(), spec()
        proposal["change"] = {"kind": "replace", "expression": "x"}
        proposal["model"] = {"baseline": "0", "effect": "-2*x", "tolerance": 0}
        result = intervention.run(original, proposal)
        self.assertEqual(result["status"], "counterexample")
        # Replacing the intermediate changes its output relative to the original
        # graph, regardless of the incorrect analyst baseline.
        self.assertEqual(result["challenge"]["max_effect_error"], 0)
        witness = result["modeling"]["worst"]["baseline"]
        self.assertEqual(witness["original"], 4 * witness["inputs"]["x"] + 1)
        self.assertEqual(witness["intervened"], 2 * witness["inputs"]["x"] + 1)
        proposal["change"] = {"kind": "mask", "mask": 3}
        proposal["model"] = {
            "baseline": "4*x+1",
            "effect": "((3*x)&3)-3*x",
            "tolerance": 0,
        }
        self.assertEqual(intervention.run(original, proposal)["status"], "supported")
        proposal["variables"]["x"] = [-3, 7]
        self.assertEqual(
            intervention.run(original, proposal)["reason"],
            "mask_requires_nonnegative_value",
        )

    def test_model_fit_never_sees_challenge_only_effect(self):
        original, proposal = graph(), spec()
        # Only x=7 changes the intervention effect. It is the challenge row
        # selected from the second block of this deterministic grid.
        original["nodes"][0]["body"] = "return p[0]/7 - p[0]/8;"
        proposal["model"] = {
            "baseline": "trunc_div(x,7)-trunc_div(x,8)+1+x",
            "effect": {"fit": "affine", "variable": "x"},
            "tolerance": 0,
        }
        result = intervention.run(original, proposal)
        self.assertEqual(result["status"], "counterexample")
        self.assertEqual(result["fit"], {"variable": "x", "slope": 0, "intercept": 0})
        self.assertEqual(result["modeling"]["violations"], 0)
        self.assertEqual(result["challenge"]["violations"], 1)
        self.assertEqual(
            result["challenge"]["worst"]["effect"],
            {
                "inputs": {"x": 7},
                "original": 9,
                "intervened": 8,
                "observed_effect": -1,
                "predicted_baseline": 9,
                "predicted_effect": 0,
                "residual": -1,
            },
        )

    def test_cross_scale_offset_and_coordinate_are_never_scalarized(self):
        for port, changed_level in (
            ({"source": "gain", "dx": 1}, 0),
            ({"source": "gain"}, 1),
            ({"coord": "phase_x", "level": 0, "mod": 2}, 0),
        ):
            with self.subTest(port=port, changed_level=changed_level):
                original, proposal = graph(), spec()
                original["nodes"][1]["inputs"].append(port)
                original["nodes"][1]["level"] = changed_level
                original["nodes"][1]["body"] = "return p[0]+p[1]+1;"
                if changed_level:
                    # Keep the whole causal path same-level except the lateral
                    # cross-scale input. Both graph samples originate at the
                    # named gain but only the same-level gain may be traversed.
                    original["nodes"][1]["inputs"][0] = "aligned"
                    original["nodes"].insert(
                        1,
                        {
                            "id": "aligned",
                            "level": 1,
                            "inputs": ["input"],
                            "body": "return 3*p[0];",
                        },
                    )
                    original["nodes"][-1]["level"] = 1
                    proposal["nodes"][0] = proposal["intervene"] = "aligned"
                    proposal["bindings"]["x"][0]["node"] = "aligned"
                result = intervention.run(original, proposal)
                self.assertEqual(result["reason"], "boundary_binding_required")
                proposal["bindings"]["y"] = [{"node": "bias", "port": 1}]
                proposal["variables"]["y"] = [0, 3]
                proposal["model"]["baseline"] = "4*x+1+y"
                self.assertEqual(
                    intervention.run(original, proposal)["status"], "supported"
                )

    def test_inactive_reads_and_duplicate_bindings_are_rejected(self):
        original, proposal = graph(), spec()
        original["nodes"][1]["body"] = "return 1;"
        self.assertEqual(
            intervention.run(original, proposal)["reason"],
            "subgraph_not_on_observed_read_path",
        )
        original = graph()
        proposal["bindings"]["y"] = [proposal["bindings"]["x"].pop()]
        proposal["variables"]["y"] = [0, 7]
        self.assertEqual(
            intervention.run(original, proposal)["reason"],
            "conflicting_boundary_aliases",
        )

    def test_node_format_failure_and_one_point_domain_are_unavailable(self):
        original, proposal = graph(), spec()
        original["nodes"][0]["bits"] = 3
        self.assertEqual(
            intervention.run(original, proposal)["reason"], "node_format_unproven"
        )
        proposal["variables"]["x"] = [0, 0]
        self.assertEqual(
            intervention.run(graph(), proposal),
            {
                "status": "unavailable",
                "checked": 0,
                "source": None,
                "reason": "challenge_domain_too_small",
            },
        )

    def test_large_domain_sample_limit_and_repeatability(self):
        original, proposal = graph(), spec()
        original["nodes"][-1].pop("bits")
        proposal["variables"]["x"] = [0, 9000]
        result = intervention.run(original, proposal)
        self.assertEqual(result["source"], "graph_sampled")
        self.assertEqual(result["checked"], 4096)
        self.assertEqual(result["challenge"]["checked"], 1024)
        self.assertEqual(result["status"], "supported")
        self.assertEqual(result, intervention.run(original, proposal))


if __name__ == "__main__":
    unittest.main()
