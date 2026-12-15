"""Semantics against in-memory synthetic DAGs, without compiling or evaluating them."""

from copy import deepcopy
import json
import unittest

from ispopt.workflow.semantics import (
    semantic_context,
    semantic_profile,
    validate_profile,
)


PROXY = "matf_arch_llvm_schedule_proxy_v1"


def fixture():
    graph = {
        "version": 1,
        "nodes": [
            {
                "id": "private_pre",
                "kind": "map",
                "bits": 14,
                "storage": "line",
                "signed": False,
                "level": 1,
                "inputs": [
                    {"source": "private_frame", "dx": -1},
                    {"source": "private_frame"},
                ],
                "body": "return (p[0] + p[1] + 1) >> 1; // private comment p[8] /",
            },
            {
                "id": "private_detached",
                "kind": "map",
                "bits": 9,
                "inputs": [{"source": "private_frame"}],
                "body": "return p[0] * t;",
            },
            {
                "id": "private_out",
                "kind": "map",
                "bits": 10,
                "signed": False,
                "inputs": [
                    {"source": "private_pre", "dy": 1},
                    {"coord": "phase_y", "mod": 2},
                    {"source": "private_frame"},
                ],
                "body": "if (p[1]) return p[0]; return p[t] / (t + 1);",
            },
        ],
        "output": "private_out",
        "contracts": {"state": False, "rounding": "private text"},
    }
    objective = {
        "graph": {
            "input_frames": ["private_frame"],
            "rules": {"topology": "At the image edge, clip to replicate edges."},
        },
        "cost_model": {"unit": PROXY, "width": 1920, "height": 1080},
    }
    evaluation = {
        "diagnostics": {
            "resource_components": {
                "logic": 33,
                "memory": 70,
                "private_component": 500,
            },
            "resource": {
                "unit": PROXY,
                "width": 1920,
                "height": 1080,
                "peak_replicated_cache_bits": 8192,
                "stages": {
                    "private_out": {
                        "weighted_logic_per_lane": 7,
                        "points": 8,
                        "read_ports_per_lane": {"private_frame": 3, "private_pre": 1},
                    },
                    "private_pre": {
                        "weighted_logic_per_lane": 11,
                        "points": 4,
                        "read_ports_per_lane": {"private_frame": 2},
                    },
                },
            },
            "unknown_diagnostics": "private text",
        },
    }
    return graph, objective, evaluation


class SemanticsTests(unittest.TestCase):
    def test_declared_lexical_and_lowered_reads_are_different_evidence(self):
        graph, objective, evaluation = fixture()
        profile = semantic_profile(graph, objective, evaluation)
        validate_profile(profile)
        self.assertEqual(
            profile["topology"],
            {
                "nodeCount": 3,
                "activeNodeCount": 2,
                "bypassedNodeCount": 1,
                "inputFrameCount": 1,
            },
        )
        self.assertEqual(
            profile["formats"]["bitWidths"],
            [
                {"bits": 9, "nodes": 1},
                {"bits": 10, "nodes": 1},
                {"bits": 14, "nodes": 1},
            ],
        )
        self.assertEqual(
            profile["contracts"],
            {
                "boundary": "declared",
                "state": "declared",
                "rounding": "declared",
                "saturation": "unspecified",
            },
        )
        reads = profile["reads"]
        self.assertEqual(reads["declaredSourcePorts"], 4)
        self.assertEqual(reads["declaredCoordinatePorts"], 1)
        self.assertEqual(reads["literalIndexReferences"], 4)
        self.assertEqual(reads["dynamicIndexSites"], 1)
        self.assertEqual(reads["physicalStageCount"], 2)
        self.assertEqual(reads["physicalConsumerEdges"], 3)
        self.assertEqual(profile["hotspots"]["largestComponent"], "memory")
        self.assertEqual(profile["hotspots"]["peakReplicatedCacheBits"], 8192)
        self.assertEqual(profile["resolution"]["basis"], "proxy_configuration")
        self.assertNotIn("private", json.dumps(profile))

    def test_private_context_is_bounded_and_keeps_ordered_coordinates(self):
        graph, objective, evaluation = fixture()
        for index in range(30):
            graph["nodes"].append(
                {
                    "id": f"unused_{index}",
                    "inputs": [],
                    "body": 'return 0; "p[99]"',
                }
            )
        first = graph["nodes"][0]
        first["inputs"] *= 12
        context = semantic_context(graph, objective, evaluation)
        self.assertEqual(context["output"], "private_out")
        self.assertEqual(len(context["nodes"]), 12)
        self.assertEqual(context["omittedNodes"], 21)
        nodes = {node["id"]: node for node in context["nodes"]}
        self.assertEqual(nodes["private_out"]["ports"][1]["kind"], "phase_y")
        self.assertEqual(nodes["private_out"]["ports"][1]["modulus"], 2)
        self.assertEqual(nodes["private_pre"]["ports"][0]["dx"], -1)
        self.assertEqual(nodes["private_pre"]["omittedPorts"], 8)
        self.assertEqual(nodes["private_pre"]["operators"]["shift_right"], 1)
        self.assertEqual(nodes["private_pre"]["operators"]["add"], 2)
        self.assertEqual(context["physicalHotspots"][0]["nodeId"], "private_pre")
        self.assertNotIn("return p", json.dumps(context))
        self.assertNotIn("private text", json.dumps(context))

    def test_structure_digest_ignores_identifier_renaming_but_tracks_order(self):
        graph, objective, evaluation = fixture()
        baseline = semantic_profile(graph, objective, evaluation)["structureHash"]
        renamed = deepcopy(graph)
        for node in renamed["nodes"]:
            node["id"] = node["id"].replace("private", "renamed")
            for port in node["inputs"]:
                if "source" in port and port["source"] != "private_frame":
                    port["source"] = port["source"].replace("private", "renamed")
        renamed["output"] = "renamed_out"
        self.assertEqual(
            semantic_profile(renamed, objective, None)["structureHash"], baseline
        )
        renamed["nodes"][0]["inputs"].reverse()
        self.assertNotEqual(
            semantic_profile(renamed, objective, None)["structureHash"], baseline
        )

    def test_point_fixture_matches_adapter_without_guessing_physical_stages(self):
        graph = {
            "version": 1,
            "output": "point",
            "nodes": [
                {
                    "id": "point",
                    "body": "int local = p[0] - t; return local < 0 ? 0 : local;",
                }
            ],
        }
        objective = {
            "graph": {"entry": "candidate(p, t)"},
            "cost_model": {"unit": "weighted_llvm_ir_proxy"},
        }
        report = semantic_profile(
            graph, objective, {"diagnostics": {"resource_components": {"logic": 1}}}
        )
        validate_profile(report)
        self.assertEqual(report["representation"], "point_kernel")
        self.assertEqual(report["topology"]["activeNodeCount"], 1)
        self.assertEqual(report["reads"]["physicalEvidence"], "unavailable")
        self.assertEqual(report["reads"]["literalIndexReferences"], 1)
        self.assertEqual(report["formats"]["bitWidths"], [])
        self.assertEqual(report["resolution"]["basis"], "unavailable")

    def test_unknown_graph_and_inconsistent_proxy_are_explicit(self):
        unknown = semantic_profile({"native": "PRIVATE"}, {}, {})
        validate_profile(unknown)
        self.assertEqual(unknown["representation"], "native_opaque")
        self.assertIsNone(unknown["topology"]["nodeCount"])
        graph, objective, evaluation = fixture()
        objective["qualification"] = {"width": 1921, "height": 1080}
        evaluation["diagnostics"]["resource"]["stages"]["private_out"][
            "read_ports_per_lane"
        ]["injected"] = 1
        report = semantic_profile(graph, objective, evaluation)
        validate_profile(report)
        self.assertTrue(report["resolution"]["conflict"])
        self.assertEqual(report["reads"]["physicalEvidence"], "unavailable")
        self.assertIsNone(report["reads"]["physicalConsumerEdges"])

    def test_public_validation_rejects_arbitrary_strings_and_bad_counts(self):
        graph, objective, evaluation = fixture()
        profile = semantic_profile(graph, objective, evaluation)
        cases = (
            ("representation", "diagnostic text"),
            ("structureHash", "not a digest"),
            ("limitations", ["private note"]),
            ("formats", {**profile["formats"], "nodeKinds": {"private": 1}}),
            ("reads", {**profile["reads"], "physicalConsumerEdges": 20000}),
            ("resolution", {**profile["resolution"], "width": True}),
            (
                "hotspots",
                {**profile["hotspots"], "componentProxy": {"routing": float("nan")}},
            ),
            ("unrecognized", "candidate implementation"),
        )
        for key, value in cases:
            with self.subTest(key=key), self.assertRaises(ValueError):
                validate_profile({**profile, key: value})
