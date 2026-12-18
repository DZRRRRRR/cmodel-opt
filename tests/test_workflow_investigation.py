"""Exercise the seven-stage investigation with synthetic graphs and a local journal."""

from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

from ispopt.explore.engine import atomic_write, read_json
from ispopt.workflow import foundation, investigation
from ispopt.workflow.autonomous import Journal


_GROUP = "single-01"
_CONFIG = {
    "version": 1,
    "brief": "Retain the rounded difference.",
    "maxStepsPerRound": 4,
}
_BINDINGS = {"x": "p[0]", "y": "p[1]"}
_DOMAIN = {"x": [0, 7], "y": [0, 7]}
_REFERENCE = "(y + 2) // 4 - (x + 2) // 4"
_SOURCE = "return (p[1] + 2) / 4 - (p[0] + 2) / 4;"
_HOLDOUT = "PRIVATE_HOLDOUT_FIXTURE"


def request(round_number=1, *, source=_SOURCE, label=""):
    return {
        "plan": {
            "model_instructions": "Retain the evaluation gates.",
            "development_memory": {"metric": f"PUBLIC_MEMORY_{label}"},
        },
        "context": {
            "round": round_number,
            "baseline": {
                "graph": {
                    "output": "point",
                    "nodes": [{"id": "point", "inputs": ["x", "y"], "body": source}],
                },
                "evaluation": {"development_cost": 30},
            },
            "objective": {"limits": {"max": 0}},
            "history": [{"cost": 23, "note": f"PUBLIC_HISTORY_{label}"}]
            if round_number > 1
            else [],
            "parents": [{"id": "original"}],
            "holdout": _HOLDOUT,
        },
    }


def stages(reference=_REFERENCE, *, label=""):
    return (
        {
            "purpose": f"Compute the rounded difference {label}.",
            "mechanisms": [
                {
                    "node": "point",
                    "role": "Round each input before subtraction.",
                    "necessity": "The subtraction can depend on both rounding residues.",
                    "evidence": "The source divides both biased port values.",
                }
            ],
            "unknowns": ["Whether the difference suffices without residues."],
        },
        {
            "models": [
                {
                    "id": "m1",
                    "node": "point",
                    "law": f"Independent rounding {label}.",
                    "bindings": _BINDINGS,
                    "domain": _DOMAIN,
                    "reference": reference,
                    "invariants": ["The divisor is positive."],
                }
            ],
        },
        {
            "challenges": [
                {
                    "id": "q1",
                    "model": "m1",
                    "assumption": "Both rounded values must be materialized.",
                    "rival": "A residue may capture their coupling.",
                    "distinguishing_input": "Pairs with equal differences across rounding boundaries.",
                    "falsifier": "Unequal reference outputs at equal considered signals.",
                }
            ],
        },
        {
            "ideas": [
                {
                    "id": "d1",
                    "challenge": "q1",
                    "principle": "Represent the input difference and rounding residue.",
                    "assumption": "One low-order residue suffices.",
                    "eliminated_work": "One full intermediate.",
                    "counterexample": "Equal input difference yielding unequal rounded difference.",
                },
                {
                    "id": "d2",
                    "challenge": "q1",
                    "principle": "Encode the quotient and residue for each input.",
                    "assumption": "The pair of rounded values is sufficient.",
                    "eliminated_work": "Retained full sample state.",
                    "counterexample": "Two pairs of equal visible quotients with distinct reference values.",
                },
            ]
        },
    )


def trial(
    route="d1",
    *,
    reference=_REFERENCE,
    alternative=None,
    signals=None,
    tolerance=0,
    label="",
):
    routes = {
        "d1": ("(y - x + 2) // 4", ["y - x"]),
        "d2": (_REFERENCE, ["(x + 2) // 4", "(y + 2) // 4"]),
    }
    default_alternative, default_signals = routes[route]
    return {
        "action": "test",
        "id": route,
        "node": "point",
        "bindings": deepcopy(_BINDINGS),
        "claim": {
            "reference": reference,
            "variables": deepcopy(_DOMAIN),
            "tolerance": tolerance,
            "alternative": alternative
            if alternative is not None
            else default_alternative,
        },
        "signals": signals if signals is not None else default_signals,
        "principle": f"Test the route's available information {label}.",
        "assumption": "Its visible signals determine the result.",
        "eliminated_work": "Avoid storing the full inputs.",
        "counterexample": "Same visible signals with dissimilar outputs.",
        "rival": "Full intermediates retain more information than required.",
        "prediction": "The maximum local error is zero.",
    }


def repair(*, label=""):
    return trial(alternative=_REFERENCE, signals=["y - x", "x & 3"], label=label)


def conclude(*selected):
    return {
        "action": "conclude",
        "selected": list(selected),
        "reason": "Compare the tested representations.",
        "next_test": "Check actual port mapping.",
    }


class InvestigationTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory(prefix="investigation-unit-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        (self.root / "groups" / _GROUP).mkdir(parents=True)
        self.journal = Journal(
            self.root,
            {
                "protocolHash": "1" * 64,
                "deliveryId": "2" * 48,
                "taskCard": {
                    "groups": [{"id": _GROUP, "strategy": "research"}],
                    "deepResearch": foundation.policy_card(_CONFIG),
                    "budget": {"rounds": 3},
                },
                "holdout": _HOLDOUT,
                "events": [],
            },
        )

    def run_research(self, packet, responses, *, journal=None):
        calls = []
        available = iter(responses)

        def propose(incoming):
            calls.append(deepcopy(incoming))
            response = next(available)
            if isinstance(response, BaseException):
                raise response
            return deepcopy(response)

        factory = Mock(return_value=Mock(propose=propose, usage={"outputTokens": 8}))
        investigation.guide(packet, _CONFIG, journal or self.journal, _GROUP, factory)
        self.assertEqual(factory.call_count, len(responses))
        return calls

    def round_report(self, round_number=1):
        return investigation.reports(self.journal.state)[_GROUP][round_number - 1]

    def test_refuted_route_can_be_repaired_and_compete_with_second_route(self):
        incoming = request()
        calls = self.run_research(
            incoming, (*stages(), trial(), repair(), trial("d2"), conclude("d1", "d2"))
        )
        report = self.round_report()
        self.assertEqual(
            [step["status"] for step in report["steps"]],
            [
                *foundation.COMPLETED,
                "information_loss",
                "supported",
                "supported",
                "concluded",
            ],
        )
        first, revised = report["steps"][4:6]
        self.assertEqual(first["source"], "source_exhaustive")
        self.assertEqual(first["minimumWorstError"], "1")
        self.assertEqual(first["repairBits"], 2)
        self.assertEqual(revised["minimumWorstError"], "0")
        self.assertEqual(report["selected"], ["d1", "d2"])
        self.assertEqual(
            calls[5]["context"]["investigation"]["steps"][0]["evidence"]["status"],
            "information_loss",
        )
        handoff = incoming["context"]["investigation"]
        self.assertEqual(handoff["selected"], ["d1", "d2"])
        self.assertIsNotNone(handoff["refutations"][0]["witness"])
        self.assertNotIn("refutations", json.dumps(report))
        self.assertNotIn(_REFERENCE, json.dumps(report))

    def test_repeated_experiment_stalls_even_when_explanation_changes(self):
        incoming = request()
        self.run_research(
            incoming, (*stages(), trial(), trial(label="different prose"))
        )
        report = self.round_report()
        self.assertEqual(report["stop"], "stalled")
        self.assertEqual(report["steps"][-1]["status"], "duplicate")
        self.assertEqual(report["selected"], [])

    def test_mathematical_problem_cannot_be_swapped_or_weakened(self):
        for replacement in (
            {"reference": "y - x"},
            {"variables": {"x": [0, 1], "y": [0, 1]}},
            {"tolerance": 1},
        ):
            with self.subTest(replacement=replacement):
                self.assert_changed_problem_rejected(claim_update=replacement)
        self.assert_changed_problem_rejected(update={"node": "different_node"})
        self.assert_changed_problem_rejected(
            update={"bindings": {"x": "p[1]", "y": "p[0]"}}
        )

    def assert_changed_problem_rejected(self, *, update=None, claim_update=None):
        initial = request()
        records = []
        for response in (*stages(), trial()):
            packet = investigation.research_request(initial, _CONFIG, records, None)
            records.append(investigation.accept(packet, response))
        packet = investigation.research_request(initial, _CONFIG, records, None)
        replaced = repair()
        replaced.update(update or {})
        replaced["claim"].update(claim_update or {})
        with self.assertRaises(ValueError):
            investigation.accept(packet, replaced)

    def test_screening_requires_two_routes_and_their_latest_support(self):
        initial = request()
        records = []
        for response in (*stages(), repair()):
            packet = investigation.research_request(initial, _CONFIG, records, None)
            records.append(investigation.accept(packet, response))
        packet = investigation.research_request(initial, _CONFIG, records, None)
        with self.assertRaises(ValueError):
            investigation.accept(packet, conclude("d1"))
        records.append(investigation.accept(packet, trial("d2")))
        packet = investigation.research_request(initial, _CONFIG, records, None)
        records.append(investigation.accept(packet, trial()))
        packet = investigation.research_request(initial, _CONFIG, records, None)
        with self.assertRaises(ValueError):
            investigation.accept(packet, conclude("d1"))
        self.assertEqual(
            investigation.accept(packet, conclude("d2"))["evidence"]["status"],
            "concluded",
        )

    def test_mismatching_source_overrides_local_arithmetic_support(self):
        self.run_research(
            request(),
            (
                *stages("y - x"),
                trial(reference="y - x", alternative="y - x"),
                trial("d2", reference="y - x", alternative="y - x", signals=["x", "y"]),
                conclude(),
            ),
        )
        report = self.round_report()
        self.assertEqual(report["stop"], "concluded")
        first = report["steps"][4]
        self.assertEqual(first["maxError"], "0")
        self.assertEqual(first["source"], "reference_mismatch")
        self.assertEqual(first["status"], "reference_mismatch")

    def test_next_round_receives_only_prior_round_research_and_development_inputs(self):
        for round_number, label in enumerate(
            ("EARLIER_ROUND", "PRIOR_ROUND", "THIS_ROUND"), 1
        ):
            incoming = request(round_number, label=label)
            calls = self.run_research(
                incoming,
                (
                    *stages(label=label),
                    trial(label=label),
                    repair(label=label),
                    trial("d2", label=label),
                    conclude("d1"),
                ),
            )
            self.journal.event(
                "provider_attempt",
                "search",
                group=_GROUP,
                round=round_number,
                plan=incoming["plan"],
            )
        third = calls[0]["context"]
        previous = third["investigation"]["previous_round"]
        self.assertIn("PRIOR_ROUND", json.dumps(previous))
        self.assertNotIn("EARLIER_ROUND", json.dumps(previous))
        self.assertIn("PUBLIC_HISTORY_THIS_ROUND", json.dumps(third["development"]))
        self.assertIn("PUBLIC_MEMORY_THIS_ROUND", json.dumps(third["development"]))
        self.assertNotIn(_HOLDOUT, json.dumps(calls))

    def test_transport_failure_does_not_resend_on_restart(self):
        self.run_research(request(), (OSError("transport details"),))
        self.assertEqual(self.round_report()["steps"][-1]["status"], "transport_error")
        resumed = Journal(self.root, read_json(self.journal.path))
        self.run_research(request(), (), journal=resumed)
        self.assertEqual(len(resumed.state["events"]), 2)

    def test_interruption_does_not_resend_on_restart(self):
        provider = Mock()
        provider.propose.side_effect = KeyboardInterrupt()
        with self.assertRaises(KeyboardInterrupt):
            investigation.guide(
                request(), _CONFIG, self.journal, _GROUP, lambda: provider
            )
        self.assertEqual(self.round_report()["steps"][-1]["status"], "interrupted")
        self.assertEqual(self.round_report()["stop"], "fallback")
        resumed = Journal(self.root, read_json(self.journal.path))
        self.run_research(request(), (), journal=resumed)
        self.assertEqual(len(resumed.state["events"]), 1)

    def test_private_record_tampering_is_rejected_before_retry(self):
        self.run_research(request(), (*stages(), trial(), trial("d2"), conclude("d2")))
        verified = investigation.verify_records(
            self.root, self.journal.state, private=True
        )
        self.assertEqual(len(verified[_GROUP][0]["records"]), 7)
        path = self.root / "groups" / _GROUP / "investigation-01-05.json"
        record = read_json(path)
        record["proposal"]["principle"] = "A tampered private field"
        atomic_write(path, record)
        with self.assertRaises(ValueError):
            investigation.verify_records(self.root, self.journal.state)
        factory = Mock()
        with self.assertRaises(ValueError):
            investigation.guide(request(), _CONFIG, self.journal, _GROUP, factory)
        factory.assert_not_called()


if __name__ == "__main__":
    unittest.main()
