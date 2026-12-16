"""Check hypothesis lineage using synthetic development ledger rows."""

from copy import deepcopy
import json
import unittest

from ispopt.workflow.hypothesis import design_evidence
from ispopt.workflow.inquiry import (
    inquiry_graph,
    inquiry_parent,
    inquiry_schema,
    parse_inquiry,
)


def declaration(relation="new", *sources):
    return {
        "relation": relation,
        "sources": list(sources),
        "principle": "PRIVATE_MECHANISM",
        "assumption": "PRIVATE_ASSUMPTION",
        "counterexample": "PRIVATE_COUNTEREXAMPLE",
    }


def attempt(number, round_number, inquiry=None, *, status="scored", parent="original"):
    row = {
        "id": f"c{number:03}",
        "round": round_number,
        "status": status,
        "parent": parent,
        "category": status,
    }
    if inquiry is not None:
        row["inquiry"] = inquiry
    if status in ("scored", "error", "duplicate"):
        row["graph"] = {"opaque_graph": f"PRIVATE_GRAPH_{number}"}
    if status == "scored":
        row["evaluation"] = {
            "passes": True,
            "exact": False,
            "cost": 100,
            "error": {"mae": 1, "p99": 3, "max": 5},
        }
    return row


def nodes(graph):
    return {node["id"]: node for node in graph["nodes"]}


def baseline():
    return {
        "id": "original",
        "graph": {"opaque_graph": "PRIVATE_BASELINE"},
        "evaluation": {
            "cost": 100,
            "passes": True,
            "exact": True,
            "error": {"mae": 0, "p99": 0, "max": 0},
        },
    }


def design(metric="total_delta", threshold=-10):
    return {
        "version": 1,
        "structure_family": "sampling",
        "affected_paths": [],
        "expected_delta": {
            "logic": None,
            "memory": None,
            "traffic": None,
            "total": -20,
        },
        "preserved_invariants": ["quality_limits"],
        "falsifier": {"metric": metric, "op": "ge", "threshold": threshold},
    }


class InquiryTests(unittest.TestCase):
    def test_shapes_and_schema_are_strict_and_detached(self):
        valid = declaration("combine", "h001", "h002", "h010")
        parsed = parse_inquiry(valid)
        self.assertEqual(valid, parsed)
        parsed["sources"].clear()
        self.assertEqual(len(valid["sources"]), 3)
        schema = inquiry_schema()
        self.assertEqual(set(schema["required"]), set(valid))
        self.assertFalse(schema["additionalProperties"])
        schema["properties"]["relation"]["enum"].clear()
        self.assertIn("new", inquiry_schema()["properties"]["relation"]["enum"])
        for invalid in [
            None,
            {},
            declaration("unlinked"),
            declaration("new", "h001"),
            declaration("refine"),
            declaration("combine", "h001"),
            declaration("combine", "h001", "h002", "h003", "h004"),
            declaration("combine", "h001", "h001"),
            declaration("retry", "h000"),
            declaration("retry", "h0001"),
            declaration("retry", "h001\n"),
            declaration("refine", "c001"),
            declaration("refine", {"id": "h001"}),
            {**valid, "relation": []},
            {**valid, "sources": ("h001", "h002")},
            {**valid, "principle": " "},
            {**valid, "counterexample": "x" * 481},
            {**valid, "assumption": 4},
            {**valid, "source": "extra field"},
        ]:
            with self.subTest(invalid=invalid):
                self.assertIsNone(parse_inquiry(invalid))

    def test_edges_use_only_linked_earlier_hypotheses(self):
        rows = [
            attempt(7, 4, declaration("combine", "h001", "h004")),
            attempt(1, 1, declaration()),
            attempt(2, 1, declaration("refine", "h001")),
            attempt(3, 2, declaration("refine", "h004")),
            attempt(4, 3, declaration("refine", "h001")),
            attempt(5, 3, declaration("refine", "h002")),
            attempt(6, 3, declaration("combine", "h001", "h999")),
        ]
        graph = inquiry_graph(rows)
        self.assertEqual(graph["version"], 1)
        self.assertEqual(
            graph["edges"],
            [
                {"source": "h001", "target": "h004", "relation": "refine"},
                {"source": "h001", "target": "h007", "relation": "combine"},
                {"source": "h004", "target": "h007", "relation": "combine"},
            ],
        )
        self.assertEqual(list(nodes(graph)), [f"h{i:03}" for i in range(1, 8)])
        self.assertEqual(nodes(graph)["h007"]["sources"], ["h001", "h004"])
        self.assertNotIn("PRIVATE_", json.dumps(graph))
        self.assertEqual(set(graph), {"version", "nodes", "edges"})
        self.assertEqual(
            set(nodes(graph)["h007"]),
            {"id", "relation", "sources", "attempts", "status", "latest", "retryable"},
        )

    def test_duplicate_reserved_invalid_and_other_group_ids_are_unavailable(self):
        rows = [
            dict(attempt(1, 1, declaration()), group="system-01"),
            dict(attempt(1, 2, declaration()), group="system-01"),
            dict(attempt(2, 1, declaration()), group="system-02"),
            dict(attempt(3, 1, declaration(), status="reserved"), group="system-01"),
            dict(attempt(4, 1, declaration()), id="original", group="system-01"),
            dict(attempt(4, 1, declaration()), id="c000", group="system-01"),
            dict(attempt(4, 1, declaration()), round=True, group="system-01"),
            dict(attempt(4, 3, declaration("refine", "h001")), group="system-01"),
            dict(attempt(5, 3, declaration("refine", "h002")), group="system-01"),
            dict(attempt(6, 3, declaration("refine", "h003")), group="system-01"),
        ]
        graph = inquiry_graph(rows, baseline={**baseline(), "group": "system-01"})
        self.assertEqual(graph["edges"], [])
        self.assertEqual(list(nodes(graph)), ["h004", "h005", "h006"])
        self.assertTrue(all(node["relation"] == "unlinked" for node in graph["nodes"]))

    def test_first_valid_retry_wins_and_refining_a_sibling_reuses_earlier_hypothesis(
        self,
    ):
        rows = [
            attempt(1, 1, declaration(), status="error"),
            attempt(2, 1, declaration("retry", "h001")),
            attempt(
                3, 2, declaration("retry", "h001"), status="invalid", parent="c999"
            ),
            attempt(4, 2, declaration("retry", "h001"), status="error", parent="c001"),
            attempt(5, 2, declaration("retry", "h001")),
            attempt(6, 2, declaration("refine", "h001")),
            attempt(7, 3, declaration("retry", "h001")),
        ]
        graph = inquiry_graph(list(reversed(rows)))
        indexed = nodes(graph)
        self.assertEqual(indexed["h001"]["attempts"], ["c001", "c004"])
        self.assertEqual(indexed["h001"]["latest"], "c004")
        self.assertEqual(indexed["h001"]["status"], "implementation_failed")
        self.assertFalse(indexed["h001"]["retryable"])
        self.assertNotIn("h004", indexed)
        for number in (2, 3, 5, 7):
            self.assertEqual(indexed[f"h{number:03}"]["relation"], "unlinked")
        self.assertEqual(
            graph["edges"], [{"source": "h001", "target": "h006", "relation": "refine"}]
        )

    def test_retry_requires_intent_and_verified_actual_parent_availability(self):
        rows = [
            dict(attempt(1, 1), has_graph=True),
            dict(
                attempt(2, 2, status="invalid", parent="c001"),
                hypothesis="PRIVATE_LEGACY",
            ),
            attempt(3, 2, status="invalid", parent="original"),
            attempt(4, 2, declaration(), status="invalid", parent="c003"),
            attempt(5, 3, declaration(), status="invalid", parent="c003"),
            dict(
                attempt(6, 3, status="invalid"),
                inquiry={},
                hypothesis="PRIVATE_MALFORMED",
            ),
            attempt(7, 3, declaration("retry", "h002"), parent="c001"),
        ]
        rows[0].pop("graph")
        initial = nodes(inquiry_graph(rows[:-1]))
        self.assertTrue(initial["h002"]["retryable"])
        self.assertFalse(any(initial[f"h{i:03}"]["retryable"] for i in range(3, 7)))
        final = nodes(inquiry_graph(rows))
        self.assertEqual(final["h002"]["attempts"], ["c002", "c007"])
        self.assertEqual(final["h002"]["relation"], "unlinked")
        self.assertEqual(final["h002"]["status"], "passing")
        self.assertFalse(final["h002"]["retryable"])

    def test_declared_parent_of_invalid_raw_proposal_matches_projection(self):
        raw = attempt(2, 2, status="invalid", parent=None)
        raw["proposal"] = {"parent": "c001", "inquiry": declaration()}
        projected = {
            **raw,
            "inquiry": declaration(),
            "inquiry_parent": inquiry_parent(raw),
        }
        projected.pop("proposal")
        parent = attempt(1, 1, declaration(), status="error")
        self.assertEqual(inquiry_parent(raw), "c001")
        self.assertEqual(
            inquiry_graph([parent, raw]), inquiry_graph([parent, projected])
        )
        self.assertTrue(nodes(inquiry_graph([parent, raw]))["h002"]["retryable"])
        self.assertFalse(nodes(inquiry_graph([raw]))["h002"]["retryable"])
        self.assertIsNone(inquiry_parent({**raw, "parent": "original"}))
        forged = {**raw, "proposal": {"parent": "c001"}, "inquiry": declaration()}
        self.assertEqual(
            nodes(inquiry_graph([parent, forged]))["h002"]["relation"], "unlinked"
        )

    def test_falsification_requires_checked_numeric_prediction(self):
        base = baseline()
        raw = attempt(1, 1)
        raw["proposal"] = {"inquiry": declaration(), "design": design()}
        raw["designEvidence"] = design_evidence(raw, base)
        projected = {**raw, "inquiry": declaration()}
        projected.pop("proposal")
        self.assertEqual(
            nodes(inquiry_graph([raw], baseline=base))["h001"]["status"],
            "prediction_failed",
        )
        self.assertEqual(
            inquiry_graph([raw], baseline=base),
            inquiry_graph([projected], baseline=base),
        )
        for edit in [
            {"falsifier_result": {"status": "falsified", "observed": 10000}},
            {"observed_delta": {**raw["designEvidence"]["observed_delta"], "total": 8}},
            {"falsifier": {"metric": "passes", "op": "eq", "threshold": 1}},
        ]:
            fake = {**projected, "designEvidence": {**raw["designEvidence"], **edit}}
            with self.subTest(edit=edit):
                self.assertEqual(
                    nodes(inquiry_graph([fake], baseline=base))["h001"]["status"],
                    "passing",
                )
        forged = deepcopy(raw)
        forged["proposal"]["design"] = design(threshold=5)
        self.assertEqual(
            nodes(inquiry_graph([forged], baseline=base))["h001"]["status"], "passing"
        )
        self.assertEqual(nodes(inquiry_graph([raw]))["h001"]["status"], "passing")

    def test_statuses_distinguish_implementation_quality_and_cost(self):
        base = baseline()
        rows = [attempt(i, 1, declaration()) for i in range(1, 6)]
        rows[0]["evaluation"]["cost"] = 120
        rows[1]["evaluation"] = {**base["evaluation"], "cost": 120}
        rows[2]["evaluation"]["passes"] = False
        rows[2]["proposal"] = {"inquiry": declaration(), "design": design("max", 4)}
        rows[2]["designEvidence"] = design_evidence(rows[2], base)
        rows[3]["evaluation"]["cost"] = True
        rows[4]["status"] = "duplicate"
        rows.append(attempt(6, 2, declaration(), status="invalid"))
        graph = inquiry_graph(rows, baseline=base)
        self.assertEqual(
            [node["status"] for node in graph["nodes"]],
            [
                "passing",
                "sample_exact",
                "quality_failed",
                "unmeasured",
                "duplicate",
                "implementation_failed",
            ],
        )


if __name__ == "__main__":
    unittest.main()
