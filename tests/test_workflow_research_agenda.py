"""Exercise inquiry dispatch, materialization and replay with synthetic ledgers."""

from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from ispopt.explore.engine import atomic_write
from ispopt.workflow import autonomous, learning
from ispopt.workflow.challenges import source_analysis_available
from ispopt.workflow.experiment import Experiment
from ispopt.workflow.guidance import enrich_request
from ispopt.workflow.hypothesis import design_evidence
from ispopt.workflow.model_context import model_state
from ispopt.workflow.research_agenda import agenda
from ispopt.workflow.runtime import ManagedExperiment
from test_workflow_inquiry import declaration, design, nodes
from test_workflow_research import (
    graphs,
    ledger,
    manual,
    reading,
    request,
    row,
    slots,
    trace_state,
)


def proposal(parent, graph, inquiry):
    return {
        "parent": parent,
        "graph": graph,
        "hypothesis": "PRIVATE_HYPOTHESIS",
        "inquiry": inquiry,
    }


def malformed_topology(identifier, round_number, parent="c001", *, inquiry=True):
    graph = deepcopy(graphs()[0])
    graph["nodes"].reverse()
    graph["nodes"][0]["body"] = "PRIVATE_REJECTED_BODY"
    graph["nodes"][0]["inputs"].append({"source": "unknown_producer"})
    graph["nodes"].append({"id": "unknown_producer", "inputs": []})
    candidate = proposal(parent, graph, declaration())
    if not inquiry:
        candidate.pop("inquiry")
    return {
        "id": identifier,
        "round": round_number,
        "slot": 2,
        "status": "invalid",
        "category": "invalid",
        "proposal": candidate,
        "reason": "graph sources must be declared earlier PRIVATE_REASON",
    }


def pending_retry(*, completed=2, batch=4):
    state = ledger(completed=completed, slots=batch)
    state["attempts"] = [state["attempts"][0], malformed_topology("c002", completed)]
    return state


def research(value):
    return value["plan"]["research"]


def reading_parts(total, logic, memory, **kwargs):
    result = reading(total, **kwargs)
    result["diagnostics"]["resource_components"] = {"logic": logic, "memory": memory}
    return result


class ResearchAgendaTests(unittest.TestCase):
    def test_schema_and_materialization_are_research_strategy_only(self):
        state = pending_retry()
        original, changed, _ = graphs()
        candidate = proposal("original", changed, declaration())
        for factory in (Experiment(Path(".")), ManagedExperiment(Path("."), None)):
            for strategy in ("research", "direct", "released"):
                with self.subTest(factory=type(factory).__name__, strategy=strategy):
                    adapter = SimpleNamespace(
                        controls=None, normalize=Mock(side_effect=deepcopy)
                    )
                    engine = factory._engine(
                        {"id": "fixture", "strategy": strategy}, adapter
                    )
                    value = engine._request(state)
                    schema = value["response_schema"]["candidate"]
                    self.assertEqual("inquiry" in schema, strategy == "research")
                    self.assertEqual(
                        "research" in value["plan"], strategy == "research"
                    )
                    if strategy != "research":
                        self.assertNotIn('"inquiry"', json.dumps(value["context"]))
                        with self.assertRaises(ValueError):
                            engine._materialize(candidate, {"original": original}, {})
                        adapter.normalize.assert_not_called()
                        continue
                    self.assertNotIn("inquiry", schema["required"])
                    attempt = {"proposal": deepcopy(candidate)}
                    self.assertEqual(
                        engine._materialize(candidate, {"original": original}, attempt),
                        ("original", changed),
                    )
                    self.assertEqual(attempt["proposal"]["inquiry"], declaration())
                    self.assertEqual(attempt["hypothesis"], "PRIVATE_HYPOTHESIS")
                    adapter.normalize.assert_called_once_with(changed)

    def test_invalid_implementation_retries_once_on_its_real_code_parent(self):
        state = pending_retry()
        state["attempts"].append(malformed_topology("c003", 2, "c002"))
        for raw in (request(state), manual("research", state)):
            with self.subTest(source=raw["context"]["task"]):
                invocation = enrich_request(raw)
                selected = research(invocation)["next_inquiry"]
                self.assertEqual(selected["kind"], "retry_implementation")
                self.assertEqual(selected["basis_id"], "c001")
                self.assertEqual(selected["sources"], ["h002"])
                self.assertEqual(selected["failed_attempt"], "c002")
                self.assertEqual(
                    selected["failure"],
                    {
                        "code": "topological_order",
                        "locations": [],
                        "forward_references": [
                            {"source": "estimator", "consumer": "out"},
                            {"source": "stencil", "consumer": "estimator"},
                        ],
                    },
                )
                indexed = nodes(research(invocation)["inquiry_graph"])
                self.assertTrue(indexed["h002"]["retryable"])
                self.assertFalse(indexed["h003"]["retryable"])
                self.assertEqual(indexed["h002"]["status"], "implementation_failed")
                self.assertNotIn(
                    "c002",
                    {parent["id"] for parent in invocation["context"]["parents"]},
                )
                assigned = slots(invocation)
                self.assertEqual(assigned[0]["mode"], "anchor")
                repairs = [
                    slot
                    for slot in assigned
                    if "retry_implementation" in slot["reason_codes"]
                ]
                self.assertEqual(len(repairs), 1)
                self.assertEqual(
                    (repairs[0]["slot"], repairs[0]["parent_id"]), (2, "c001")
                )
                self.assertEqual(
                    repairs[0]["experiment"]["structure_failure"], selected["failure"]
                )
                for value in (
                    "PRIVATE_REJECTED_BODY",
                    "PRIVATE_REASON",
                    "unknown_producer",
                ):
                    self.assertNotIn(value, json.dumps(invocation))

        before = state["attempts"][0]["graph"]
        retried = row("c004", 3, "c001", before, before, {}, "error")
        retried["status"] = "error"
        retried.pop("evaluation")
        retried["proposal"] = proposal("c001", before, declaration("retry", "h002"))
        quality = row(
            "c005",
            3,
            "c001",
            before,
            before,
            reading(60, passes=False, exact=False),
            "quality_failed",
        )
        quality["proposal"] = proposal("c001", before, declaration())
        state["attempts"].extend((retried, quality))
        state["rounds"].append(None)
        state["limits"]["rounds"] = 5
        result = research(request(state))
        indexed = nodes(result["inquiry_graph"])
        self.assertEqual(indexed["h002"]["attempts"], ["c002", "c004"])
        self.assertEqual(indexed["h002"]["status"], "implementation_failed")
        self.assertFalse(indexed["h002"]["retryable"])
        self.assertNotIn("h004", indexed)
        self.assertEqual(indexed["h005"]["status"], "quality_failed")
        self.assertIsNone(result["next_inquiry"])

    def test_legacy_intent_malformed_intent_and_budget_constraints(self):
        state = pending_retry(batch=1)
        self.assertIsNone(research(request(state))["next_inquiry"])
        (only_slot,) = slots(enrich_request(request(state)))
        self.assertNotIn(only_slot["mode"], {"repair_structure", "repair_quality"})

        state = pending_retry(completed=1)
        state["attempts"][-1]["proposal"]["parent"] = "original"
        state["limits"]["rounds"] = 1
        for value in (request(state), manual("research", state)):
            self.assertIsNone(research(value)["next_inquiry"])

        state = pending_retry()
        invalid = state["attempts"][-1] = malformed_topology("c002", 2, inquiry=False)
        invalid.update(parent="c001", hypothesis="LEGACY_PRIVATE_HYPOTHESIS")
        result = research(request(state))
        self.assertEqual(result["next_inquiry"]["sources"], ["h002"])
        self.assertEqual(nodes(result["inquiry_graph"])["h002"]["relation"], "unlinked")
        invalid["proposal"]["inquiry"] = {"principle": "MALFORMED_PRIVATE_INQUIRY"}
        result = research(request(state))
        self.assertIsNone(result["next_inquiry"])
        self.assertFalse(nodes(result["inquiry_graph"])["h002"]["retryable"])
        self.assertNotIn("MALFORMED_PRIVATE_INQUIRY", json.dumps(result))

    def test_missing_original_program_cannot_be_used_as_retry_basis(self):
        _, selected = agenda(
            {
                "round": 2,
                "slots": 2,
                "remaining": {"rounds": 1},
                "objective": {},
                "baseline": {"id": "original", "evaluation": reading(100)},
                "history": [
                    {
                        "id": "c001",
                        "round": 1,
                        "status": "invalid",
                        "parent": "original",
                        "failure_guidance": {"code": "topological_order"},
                        "inquiry": declaration(),
                    }
                ],
            }
        )
        self.assertIsNone(selected)

    def test_binding_control_has_priority_over_structure_retry(self):
        state = ledger(completed=2, slots=3)
        state["attempts"].append(malformed_topology("c003", 2))
        enhanced = enrich_request(request(state))
        self.assertIsNone(research(enhanced)["next_inquiry"])
        self.assertEqual(research(enhanced)["controlled_test"]["parent_id"], "c002")
        self.assertEqual(slots(enhanced)[0]["mode"], "anchor")
        repairs = [
            slot
            for slot in slots(enhanced)
            if "parameter_binding_test" in slot["reason_codes"]
        ]
        self.assertEqual(len(repairs), 1)
        self.assertEqual(repairs[0]["parent_id"], "c002")

    def test_combine_requires_a_passing_measured_tradeoff_and_refuses_reuse(self):
        state = ledger(completed=1, slots=3)
        first, second = state["attempts"]
        first["proposal"] = proposal("original", first["graph"], declaration())
        first["evaluation"] = reading_parts(72, 18, 54)
        second["proposal"] = proposal("original", second["graph"], declaration())
        second["evaluation"] = reading_parts(74, 56, 18, exact=False)
        second["category"] = "bounded"
        enhanced = enrich_request(request(state))
        selected = research(enhanced)["next_inquiry"]
        self.assertEqual(selected["kind"], "combine_inquiries")
        self.assertEqual(selected["sources"], ["h001", "h002"])
        self.assertEqual((selected["basis_id"], selected["other_id"]), ("c001", "c002"))
        self.assertEqual(
            selected["measurements"],
            [
                {
                    "attempt": "c001",
                    "logic": 18,
                    "memory": 54,
                    "total": 72,
                    "sample_exact": True,
                },
                {
                    "attempt": "c002",
                    "logic": 56,
                    "memory": 18,
                    "total": 74,
                    "sample_exact": False,
                },
            ],
        )
        self.assertEqual(slots(enhanced)[0]["mode"], "anchor")
        self.assertEqual(
            slots(enhanced)[1]["experiment"]["research_question"], selected
        )
        self.assertEqual(
            sum(
                "combine_inquiries" in slot["reason_codes"] for slot in slots(enhanced)
            ),
            1,
        )
        for missing in ("logic", "memory", "pass", "tradeoff"):
            changed = deepcopy(state)
            measured = changed["attempts"][1]["evaluation"]
            parts = measured["diagnostics"]["resource_components"]
            if missing == "pass":
                measured["passes"] = False
            elif missing == "tradeoff":
                parts.update(logic=57, memory=57)
            else:
                parts.pop(missing)
            with self.subTest(missing=missing):
                self.assertIsNone(research(request(changed))["next_inquiry"])
        combined = row(
            "c003",
            2,
            "c001",
            first["graph"],
            first["graph"],
            reading(60, passes=False, exact=False),
            "quality_failed",
        )
        combined["proposal"] = proposal(
            "c001", first["graph"], declaration("combine", "h002", "h001")
        )
        state["attempts"].append(combined)
        state["rounds"].append(None)
        self.assertIsNone(research(request(state))["next_inquiry"])

    def test_projected_lineage_uses_the_prediction_stored_with_the_candidate(self):
        state = ledger(completed=1)
        candidate = state["attempts"][0]
        prediction = {
            **design(threshold=-30),
            "affected_paths": [["stencil", "estimator"]],
        }
        candidate["proposal"] = {
            **proposal("original", candidate["graph"], declaration()),
            "design": prediction,
        }
        candidate["designEvidence"] = design_evidence(candidate, state["baseline"])
        public = model_state(state, research=True)
        self.assertEqual(
            public["attempts"][0]["designEvidence"], candidate["designEvidence"]
        )
        self.assertEqual(
            nodes(research(request(state))["inquiry_graph"])["h001"]["status"],
            "prediction_failed",
        )

        candidate["proposal"]["design"] = {
            **prediction,
            "falsifier": {**prediction["falsifier"], "threshold": -10},
        }
        public = model_state(state, research=True)
        self.assertNotIn("designEvidence", public["attempts"][0])
        self.assertEqual(
            nodes(research(request(state))["inquiry_graph"])["h001"]["status"],
            "sample_exact",
        )

    def test_innovation_challenge_preserves_existing_evidence_priority(self):
        value = enrich_request(request(trace_state()))
        questions = research(value)["challenges"]
        anchor, innovate = [slot["experiment"] for slot in slots(value)]
        self.assertEqual(
            questions[innovate["challenge_index"]]["kind"], "behavior_first"
        )
        self.assertEqual(innovate["research_question"]["kind"], "test_signal_subset")
        if source_analysis_available():
            self.assertEqual(
                questions[anchor["challenge_index"]]["kind"], "challenge_dependency"
            )

    def test_replay_and_provider_event_redact_text_and_exclude_future_attempts(self):
        state = pending_retry()
        state["limits"]["rounds"] = 4
        future = malformed_topology("c999", 3)
        future["proposal"]["inquiry"]["principle"] = "PRIVATE_FUTURE_MECHANISM"
        state["attempts"].append(future)
        state.update(version=1, rounds=[{"round": 1}, {"round": 2}])
        group = "system-01"
        reply = {
            "candidates": [proposal("c001", graphs()[1], declaration("retry", "h002"))]
        }
        provider_id = {"kind": "fixture"}
        local_provider = SimpleNamespace(propose=Mock(return_value=reply))
        with TemporaryDirectory() as directory:
            run = Path(directory)
            atomic_write(
                run / "experiment.json",
                {"version": 1, "groups": [{"id": group, "strategy": "research"}]},
            )
            path = run / "groups" / group
            path.mkdir(parents=True)
            atomic_write(path / "state.json", state)
            journal = autonomous.Journal(run, {"events": [], "provider": provider_id})
            provider = autonomous.GuidedProvider(
                local_provider, journal, group, direct=False
            )
            with (
                patch.object(
                    autonomous, "_provider", return_value=(local_provider, provider_id)
                ),
                patch.object(autonomous, "_check_runtime"),
            ):
                self.assertEqual(provider.propose(request(state)), reply)
            local_provider.propose.assert_called_once()
            self.assertEqual(
                journal.state["events"][0]["plan"]["research"]["next_inquiry"][
                    "sources"
                ],
                ["h002"],
            )
            events = json.dumps(journal.state["events"])
            report = learning.replay(run, group)
        self.assertNotIn(
            "h002", nodes(report["rounds"][1]["replanned"]["research"]["inquiry_graph"])
        )
        self.assertEqual(
            report["rounds"][2]["replanned"]["research"]["next_inquiry"]["sources"],
            ["h002"],
        )
        self.assertEqual(nodes(report["inquiry_graph"])["h002"]["attempts"], ["c002"])
        for value in (events, json.dumps(report), learning.markdown(report)):
            self.assertNotIn("PRIVATE_", value)
            self.assertNotIn("c999", value)
            self.assertNotIn("h999", value)


if __name__ == "__main__":
    unittest.main()
