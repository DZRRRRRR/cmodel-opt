from copy import deepcopy
import json
import unittest
from unittest.mock import patch

from ispopt.workflow.challenges import (
    _ReturnSlice,
    challenge_set,
    source_analysis_available,
)


OBJECTIVE = {
    "selection": "exact-preferred",
    "graph": {
        "input_frames": ["a", "b"],
        "node_body": "RAW_IMPLEMENTATION_HINT",
    },
    "quality_limits": {"pixel_vs_original_max": 5, "holdout_max": 812},
    "external_probe_limits": {
        "behavior_min_response": 1,
        "implementation_max_response": 3,
        "private_min_secret": 4,
        "invalid_min_response": True,
    },
    "description": "PRIVATE_DESCRIPTION",
}


def node(name, sources, body, *, level=0):
    return {
        "id": name,
        "inputs": [{"source": source} for source in sources],
        "body": body,
        "level": level,
        "extra": {"output_note": "EXTRA_TEXT"},
    }


def graph():
    return {
        "version": 1,
        "output": "finish",
        "nodes": [
            node("measure", ["a", "b"], "return (p[0] - p[1]) / 2;", level=2),
            node("unused", ["a", "b"], "return p[0] * p[1];", level=3),
            node(
                "upper",
                ["unused", "measure", "measure"],
                "return (p[1]+p[2]) / 3;",
                level=1,
            ),
            node("lower", ["measure"], "return p[0] / 2;", level=2),
            node("merge", ["upper", "lower"], "return p[0] - p[1];", level=1),
            node(
                "finish", ["merge", "unused"], "int dead = p[1]; return p[0];", level=1
            ),
        ],
    }


def math_findings():
    return {
        "items": [
            {
                "kind": "intermediate_rounding",
                "node": "upper",
                "upstream": "measure",
                "private_note": "HIDDEN_ARITHMETIC",
                "rounding_witness": {"original_result": 0, "alternative_result": 1},
            },
            {"kind": "linear_kernel", "node": "unused"},
            {"kind": "UNRECOGNIZED_EVIDENCE", "node": "measure"},
            "PRIVATE_EVIDENCE_TEXT",
        ],
    }


class PublicBehaviorTests(unittest.TestCase):
    def test_constraints_determine_behavior_independently_of_graph(self):
        from_graph = challenge_set(graph(), OBJECTIVE, math_findings())[0]
        malformed = challenge_set({"output": ["GRAPH_SENTINEL"]}, OBJECTIVE, None)
        self.assertEqual(malformed, [from_graph])
        self.assertEqual(from_graph["kind"], "behavior_first")
        self.assertEqual(
            from_graph["evidence"],
            {
                "sample_exact_preferred": True,
                "output_error_limits": {"max": 5},
                "quality_bound_count": 1,
                "probe_bound_counts": {"min": 1, "max": 1},
            },
        )
        self.assertIn("matched admissible input pairs", from_graph["test"])
        serialized = json.dumps(from_graph)
        for name in (
            "measure",
            "upper",
            "lower",
            "merge",
            "finish",
            "RAW_IMPLEMENTATION_HINT",
            "implementation_max_response",
            "HIDDEN_ARITHMETIC",
            "PRIVATE_DESCRIPTION",
        ):
            self.assertNotIn(name, serialized)

    def test_behavior_fallback_when_optional_parser_is_missing(self):
        with patch("ispopt.workflow.challenges.ast", None):
            self.assertFalse(source_analysis_available())
            questions = challenge_set(graph(), OBJECTIVE, math_findings())
        self.assertEqual([q["kind"] for q in questions], ["behavior_first"])


@unittest.skipUnless(source_analysis_available(), "checked integer AST parser required")
class SourceChallengeTests(unittest.TestCase):
    def test_prioritizes_active_cross_level_edge_and_reports_actual_first_join(self):
        original = graph()
        evidence = math_findings()
        questions = challenge_set(original, OBJECTIVE, evidence)
        self.assertEqual(len(questions), 3)
        self.assertEqual(original, graph())
        self.assertEqual(evidence, math_findings())
        ablation, substitution = questions[1:]
        self.assertEqual(ablation["approach"], "ablate_under_limits")
        self.assertEqual(substitution["approach"], "replace_information")
        observed = ablation["evidence"]
        self.assertEqual(
            (observed["source"], observed["consumer"]), ("measure", "upper")
        )
        self.assertEqual(observed["influence"], "unverified")
        self.assertEqual(observed["ports"], [1, 2])
        self.assertEqual(observed["levels"], [2, 1])
        self.assertEqual(observed["other_consumers"], ["lower"])
        self.assertEqual(observed["rejoins_at"], ["merge"])
        self.assertEqual(
            observed["output_path_prefix"], ["measure", "upper", "merge", "finish"]
        )
        self.assertEqual(
            observed["source_math"],
            [
                {
                    "item_index": 0,
                    "kind": "intermediate_rounding",
                    "relation": "edge_endpoint",
                    "local_rounding_witness": True,
                }
            ],
        )
        self.assertIn("cancellation", ablation["test"])
        self.assertIn("whether its difference survives", ablation["test"])
        self.assertIn("same proposed statistic", substitution["test"])
        self.assertNotEqual(observed["source"], substitution["evidence"]["source"])
        rendered = json.dumps(questions)
        for value in (
            "unused",
            "return ",
            "p[0]",
            "EXTRA_TEXT",
            "UNRECOGNIZED_EVIDENCE",
            "HIDDEN_ARITHMETIC",
            "PRIVATE_EVIDENCE_TEXT",
        ):
            self.assertNotIn(value, rendered)

    def test_loop_index_bounds_control_flow_and_killed_assignment(self):
        original = {
            "output": "compute",
            "nodes": [
                node(
                    "compute",
                    ["a", "a", "b", "b", "a"],
                    "int value = p[4]; value = 0; "
                    "for (int i = 0; i < 2; ++i) value += p[i]; "
                    "if (p[2]) value += 2; if (0) value += p[3]; return value;",
                )
            ],
        }
        questions = challenge_set(original, OBJECTIVE, None)
        sources = {q["evidence"]["source"]: q["evidence"] for q in questions[1:]}
        self.assertEqual(sources["a"]["ports"], [0, 1])
        self.assertEqual(sources["b"]["ports"], [2])
        self.assertEqual(sources["a"]["source_kind"], "external_input")

    def test_round_variation_is_deterministic_and_keeps_behavior_fixed(self):
        args = (graph(), OBJECTIVE, math_findings())
        first, second = (challenge_set(*args, round_number=i) for i in (1, 2))
        self.assertEqual(challenge_set(*args), first)
        self.assertEqual(challenge_set(*args, round_number=2), second)
        self.assertEqual(first[0], second[0])
        self.assertNotEqual(
            first[1]["evidence"]["source"], second[1]["evidence"]["source"]
        )

    def test_shadowed_bindings_degrade_without_misattributing_ports(self):
        for body in (
            "int x = p[0]; { int x = p[1]; } return x;",
            "int t = p[0]; return t;",
            "int p = 3; return p;",
            "int x = p[0]; for(int x=0; x<1; ++x) { int y = p[1]; } return x;",
        ):
            with self.subTest(body=body):
                self.assertEqual(_ReturnSlice(2).reads(body), set())
        self.assertEqual(
            _ReturnSlice(2).reads("{ int x = p[1]; } { int x = p[0]; return x; }"),
            {0},
        )

    def test_malformed_disconnected_and_unparseable_graphs_degrade_to_behavior(self):
        duplicate, cycle, dangling, opaque, oversized = (graph() for _ in range(5))
        duplicate["nodes"].append(deepcopy(duplicate["nodes"][0]))
        cycle["nodes"][0]["inputs"][0]["source"] = "finish"
        dangling["nodes"][-1]["inputs"][0]["source"] = "unlisted_stream"
        opaque["nodes"][-1]["body"] = "unsupported expression;"
        oversized["nodes"][-1]["body"] = "return " + "(" * 5000 + ");"
        constant = graph()
        constant["nodes"][-1]["body"] = "return 7;"
        behavior = challenge_set(None, OBJECTIVE, None)
        for invalid in (duplicate, cycle, dangling, opaque, oversized, constant):
            with self.subTest(invalid=invalid["nodes"][-1]["body"][:20]):
                self.assertEqual(challenge_set(invalid, OBJECTIVE, {}), behavior)


if __name__ == "__main__":
    unittest.main()
