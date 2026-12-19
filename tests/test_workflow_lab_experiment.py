"""Exercise locally derived program references and revision evidence offline."""

from copy import deepcopy
import unittest

from ispopt.workflow import lab_experiment, lead, lead_evidence, oracle


_CONFIG = {
    "version": 1,
    "brief": "Retain the exact local integer behavior.",
    "lead": "local",
    "maxActionsPerRound": 8,
    "developmentProbes": True,
}
_ALIASES = "xyzwuvst"


def _graph(body="return p[0];", width=1):
    return {
        "version": 1,
        "output": "point",
        "nodes": [
            {
                "id": "point",
                "inputs": [f"input_{i}" for i in range(width)],
                "body": body,
            }
        ],
    }


def _target(width=1, bounds=(0, 3)):
    aliases = _ALIASES[:width]
    return {
        "kind": "node",
        "node": "point",
        "bindings": {name: f"p[{i}]" for i, name in enumerate(aliases)},
        "variables": {name: list(bounds) for name in aliases},
    }


def _trace(rows):
    columns = ["input_delta", "region", "original_output"]
    return {
        "objective": {"information_columns": columns},
        "baseline": {
            "exact": True,
            "passes": True,
            "diagnostics": {
                "information_trace": {"version": 1, "columns": columns, "rows": rows}
            },
        },
    }


def _program(code="result = x", *, target=None, parents=(), tolerance=0):
    return {
        "action": "program",
        "parents": list(parents),
        "purpose": "Check the candidate on the local reference panel.",
        "target": _target() if target is None else target,
        "code": code,
        "tolerance": tolerance,
    }


def _record(proposal, evidence, identifier="r1a1"):
    return {
        "id": identifier,
        "role": "lead",
        "proposal": proposal,
        "evidence": evidence,
    }


def _accept(graph, records, proposal, *, local=None, config=None):
    local = {} if local is None else local
    config = _CONFIG if config is None else config
    request = {
        "plan": {},
        "context": {
            "round": 1,
            "baseline": {"graph": graph, "evaluation": {}},
            "objective": {},
            "history": [],
            "parents": [],
        },
    }
    packet = lead.research_request(request, config, records, 1, len(records) + 1, local)
    record = lead.accept(packet, proposal, records, local)
    records.append(record)
    return record


def _handoff(*parents):
    return {
        "action": "handoff",
        "parents": list(parents),
        "principle": "Preserve the derived integer behavior.",
        "prediction": "The local result matches on the declared test panel.",
        "risk": "The larger engineering domain may reveal additional cases.",
        "next_test": "Run the development evaluator on the constructed graph.",
    }


class LabExperimentTests(unittest.TestCase):
    def test_display_rounding_does_not_hide_an_exact_tolerance_violation(self):
        actual, expected = [-1e-20, 0.0, 0.5], [1, 1, 1]
        self.assertEqual(abs(actual[0] - expected[0]), 1.0)
        self.assertEqual(lab_experiment._violations(actual, expected, 1), {0})

    def test_checks_declared_node_format_before_using_local_samples(self):
        graph = _graph()
        graph["nodes"][0].update(kind="map", bits=1, signed=False)
        result = lab_experiment.run(
            graph, {}, _program(target=_target(bounds=(1, 2))), []
        )
        self.assertEqual((result["status"], result["checked"]), ("unavailable", 0))
        self.assertIn("declared node format", result["reason"])
        result = lab_experiment.run(
            graph, {}, _program(target=_target(bounds=(0, 1))), []
        )
        self.assertEqual((result["status"], result["checked"]), ("supported", 2))

        graph["nodes"][0].update(kind="scalar", bits=2, signed=True)
        result = lab_experiment.run(
            graph, {}, _program(target=_target(bounds=(-2, 1))), []
        )
        self.assertEqual((result["status"], result["checked"]), ("supported", 4))
        result = lab_experiment.run(
            graph, {}, _program(target=_target(bounds=(-3, 1))), []
        )
        self.assertEqual((result["status"], result["checked"]), ("unavailable", 0))

        # Reduction format constrains the aggregate, while this panel measures
        # the signed int32 contribution of each independent input row.
        graph["nodes"][0].update(kind="sum", bits=1, signed=False)
        result = lab_experiment.run(
            graph, {}, _program(target=_target(bounds=(-2, 2))), []
        )
        self.assertEqual((result["status"], result["checked"]), ("supported", 5))

    def test_declared_input_domain_must_fit_known_upstream_format(self):
        graph = _graph()
        graph["nodes"][0]["inputs"] = [{"source": "producer"}]
        graph["nodes"].insert(
            0,
            {
                "id": "producer",
                "kind": "map",
                "bits": 1,
                "signed": False,
                "inputs": ["input_0"],
                "body": "return p[0] & 1;",
            },
        )
        result = lab_experiment.run(
            graph, {}, _program(target=_target(bounds=(0, 2))), []
        )
        self.assertEqual((result["status"], result["checked"]), ("unavailable", 0))
        self.assertIn("source port format", result["reason"])
        result = lab_experiment.run(
            graph, {}, _program(target=_target(bounds=(0, 1))), []
        )
        self.assertEqual((result["status"], result["checked"]), ("supported", 2))

    def test_lead_restricts_trace_even_when_supplied_and_publishable_counts_are_checked(
        self,
    ):
        graph = _graph()
        local = _trace([[20, 21, 20]])
        proposal = _program(target={"kind": "trace", "bindings": {"x": "input_delta"}})
        disabled = _CONFIG | {"developmentProbes": False}
        refused = _accept(graph, [], proposal, local=local, config=disabled)
        self.assertEqual(
            lead._reading(refused),
            {
                "action": "program",
                "parents": [],
                "status": "unavailable",
                "source": None,
                "checked": 0,
            },
        )
        measured = _accept(graph, [], proposal, local=local)
        self.assertEqual(measured["evidence"]["source"], "development_trace")
        measured = lead._reading(measured)
        step = {
            **measured,
            "index": 1,
            "id": "r1a1",
            "role": "lead",
            "startedAt": "2026-01-02T12:00:00.000000Z",
            "endedAt": "2026-01-02T12:00:00.000000Z",
            "durationMs": 0,
            "usage": {},
            "requestHash": "a" * 64,
            "responseHash": "b" * 64,
        }
        report = {"round": 1, "steps": [step], "selected": [], "stop": "in_progress"}
        policy = lead.policy_card(_CONFIG) | {
            "providers": {"lead": {"kind": "local", "fingerprint": "a" * 64}}
        }
        lead_evidence.validate_rounds([report], policy)
        with self.assertRaises(ValueError):
            lead_evidence.validate_rounds(
                [report], policy | {"developmentProbes": False}
            )
        for source, count in (
            ("development_trace", 513),
            ("source_sampled", 4095),
            ("source_exhaustive", 0),
        ):
            with (
                self.subTest(source=source, count=count),
                self.assertRaises(ValueError),
            ):
                lead_evidence.validate_rounds(
                    [report | {"steps": [step | {"source": source, "checked": count}]}],
                    policy,
                )

    def test_exhaustive_reference_uses_original_c_truncation_and_remainder(self):
        graph = _graph("return (p[0] / 3) + (p[0] % 3);")
        target = _target(bounds=(-5, 5))
        exact = "q = trunc_div(x, 3)\nresult = q + (x - q * 3)"
        record = lab_experiment.run(graph, {}, _program(exact, target=target), [])
        self.assertEqual(
            (record["status"], record["source"]), ("supported", "source_exhaustive")
        )
        self.assertEqual(
            (record["domain_size"], record["checked"], record["max_error"]), (11, 11, 0)
        )
        self.assertIsNone(record["witness"])

        floor = lab_experiment.run(
            graph, {}, _program("result = x // 3 + x % 3", target=target), []
        )
        self.assertEqual(floor["status"], "counterexample")
        self.assertEqual(floor["violating_rows"], 4)
        self.assertEqual(
            floor["witness"],
            {
                "row": 0,
                "inputs": {"x": -5},
                "reference": -3,
                "alternative": -1,
                "error": 2,
            },
        )

    def test_five_to_eight_port_large_domains_use_stable_distinct_samples(self):
        for width in range(5, 9):
            with self.subTest(width=width):
                expression = " + ".join(f"p[{i}] * {i + 1}" for i in range(width))
                graph = _graph("return " + expression + ";", width)
                target = _target(width, (-4, 3))
                source = "result = " + " + ".join(
                    f"{name} * {i + 1}" for i, name in enumerate(_ALIASES[:width])
                )
                exact = lab_experiment.run(
                    graph, {}, _program(source, target=target), []
                )
                self.assertEqual(
                    (exact["status"], exact["source"]), ("supported", "source_sampled")
                )
                self.assertEqual(exact["checked"], 4096)
                self.assertEqual(exact["domain_size"], 8**width)
                reordered = deepcopy(target)
                for field in ("bindings", "variables"):
                    reordered[field] = dict(reversed(tuple(reordered[field].items())))
                again = lab_experiment.run(
                    graph, {}, _program(source, target=reordered), []
                )
                self.assertEqual(again, exact)
                cases = list(lab_experiment._grid(((-4, 3),) * width, 8**width))
                self.assertEqual(len(set(cases)), 4096)
                self.assertIn((-4,) * width, cases)
                self.assertIn((3,) * width, cases)

    def test_oracle_requires_exact_read_ports_and_a_live_original_node(self):
        graph = _graph("return p[1];", 2)
        exact = {
            "kind": "node",
            "node": "point",
            "bindings": {"x": "p[1]"},
            "variables": {"x": [0, 3]},
        }
        self.assertEqual(
            lab_experiment.run(graph, {}, _program(target=exact), [])["status"],
            "supported",
        )
        with self.assertRaisesRegex(ValueError, "ports read"):
            oracle.local_reference(graph, "point", {"x": "p[0]"}, {"x": (0, 3)})
        with self.assertRaisesRegex(ValueError, "ports read"):
            oracle.local_reference(
                graph, "point", {"x": "p[0]", "y": "p[1]"}, {"x": (0, 3), "y": (0, 3)}
            )
        with self.assertRaisesRegex(ValueError, "complete binding"):
            oracle.local_reference(graph, "point", {"x": "p[9]"}, {"x": (0, 3)})
        graph["nodes"].insert(
            0, {"id": "dead", "inputs": ["input_0"], "body": "return p[0];"}
        )
        graph["nodes"][1]["inputs"][0] = "dead"
        with self.assertRaisesRegex(ValueError, "active original output path"):
            oracle.local_reference(graph, "dead", {"x": "p[0]"}, {"x": (0, 3)})

    def test_invalid_node_trace_and_program_inputs_can_be_repaired(self):
        graph = _graph()
        local = _trace([[41, 81, 41], [42, 81, 42]])
        good = {"kind": "trace", "bindings": {"x": "input_delta"}}
        invalid = [
            _program(target=_target(bounds=(-32769, 3))),
            _program(target=_target(bounds=(False, 3))),
            _program(target=_target() | {"bindings": {"x": "p[1]"}}),
            _program(target={"kind": "trace", "bindings": {"x": "original_output"}}),
            _program(target={"kind": "trace", "bindings": {"x": "row"}}),
            _program(
                target={
                    "kind": "trace",
                    "bindings": {"x": "input_delta", "y": "input_delta"},
                }
            ),
            _program("result = original_output", target=good),
            _program("result = x // 0", target=good),
            _program("result = x\n#" + "a" * 4096, target=good),
            _program(tolerance=-1),
        ]
        for proposal in invalid:
            with self.subTest(
                proposal=proposal["target"], tolerance=proposal["tolerance"]
            ):
                evidence = lab_experiment.run(graph, local, proposal, [])
                self.assertEqual(
                    (evidence["status"], evidence["checked"], evidence["source"]),
                    ("unavailable", 0, None),
                )
                self.assertNotIn("witness", evidence)
                repair = lab_experiment.run(
                    graph,
                    local,
                    _program(target=good, parents=("r1a1",)),
                    [_record(proposal, evidence)],
                )
                self.assertEqual(
                    (repair["status"], repair["checked"], repair["source"]),
                    ("supported", 2, "development_trace"),
                )
                self.assertEqual(
                    repair["comparison"],
                    {"parent": "r1a1", "status": "no_previous_reading"},
                )

    def test_paired_revision_counts_fixed_regressed_and_persistent_rows(self):
        graph = _graph()
        prev = _program("result = x + (x < 2)")
        past = _record(prev, lab_experiment.run(graph, {}, prev, []))
        revised = _program("result = x + (1 <= x <= 2)", parents=(past["id"],))
        result = lab_experiment.run(graph, {}, revised, [past])
        self.assertEqual(result["status"], "counterexample")
        self.assertEqual(
            result["comparison"],
            {
                "parent": "r1a1",
                "status": "paired",
                "fixed": 1,
                "regressed": 1,
                "still_failing": 1,
                "both_pass": 1,
                "previous_max_error": 1,
            },
        )
        resolved = lab_experiment.run(
            graph, {}, _program(parents=(past["id"],)), [past]
        )
        self.assertEqual(
            (resolved["status"], resolved["comparison"]["fixed"]), ("supported", 2)
        )

    def test_different_domains_references_observation_rows_and_tolerances_are_not_paired(
        self,
    ):
        trace_target = {"kind": "trace", "bindings": {"x": "input_delta"}}
        cases = [
            (
                _graph(),
                {},
                _program(),
                _graph(),
                {},
                _program(target=_target(bounds=(0, 5))),
            ),
            (_graph(), {}, _program(), _graph("return p[0] + 1;"), {}, _program()),
            (_graph(), {}, _program(), _graph(), {}, _program(tolerance=1)),
            (
                _graph(),
                _trace([[1, 0, 1]]),
                _program(target=trace_target),
                _graph(),
                _trace([[2, 0, 2]]),
                _program(target=trace_target),
            ),
            (
                _graph(),
                _trace([[1, 0, 1]]),
                _program(target=trace_target),
                _graph(),
                _trace([[1, 0, 2]]),
                _program(target=trace_target),
            ),
        ]
        for graph, local, proposal, new_graph, new_local, next_proposal in cases:
            with self.subTest(
                graph=new_graph,
                target=next_proposal["target"],
                tolerance=next_proposal["tolerance"],
            ):
                parent = _record(
                    proposal, lab_experiment.run(graph, local, proposal, [])
                )
                revised = next_proposal | {"parents": [parent["id"]]}
                result = lab_experiment.run(new_graph, new_local, revised, [parent])
                self.assertEqual(
                    result["comparison"],
                    {"parent": "r1a1", "status": "different_target_or_tolerance"},
                )

    def test_lead_rejects_program_counterexample_and_hypothesis_but_preserves_control(
        self,
    ):
        graph = _graph()
        records = []
        idea = _accept(
            graph,
            records,
            {
                "action": "hypothesis",
                "parents": [],
                "nodes": ["point"],
                "principle": "Preserve the observed offset.",
                "prediction": "A locally derived program yields the same integers.",
                "falsifier": "Different output on any original source input.",
            },
        )
        control = _accept(graph, records, _program())
        measured = _accept(
            graph,
            records,
            _program("result = x + 1", parents=(idea["id"], control["id"])),
        )
        self.assertEqual(control["evidence"]["status"], "supported")
        self.assertEqual(measured["evidence"]["status"], "counterexample")
        self.assertEqual(measured["evidence"]["comparison"]["regressed"], 4)
        public = {entry["id"]: lead._reading(entry) for entry in records}
        self.assertEqual(lead_evidence.eligible(public), {control["id"]})
        for entry in (idea, measured):
            with self.subTest(identifier=entry["id"]), self.assertRaises(ValueError):
                _accept(graph, records, _handoff(entry["id"]))
        self.assertEqual(
            _accept(graph, records, _handoff(control["id"]))["evidence"]["status"],
            "handed_off",
        )
