"""Exercise deep research receipts from local tools through public verification."""

from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from ispopt.workflow import lead, lead_evidence, research_depth

_CONFIG = {
    "version": 2,
    "depth": "deep",
    "brief": "Distinguish rounding mechanisms.",
    "lead": "local",
    "maxActionsPerRound": 5,
}
_PRIVATE = "PRIVATE_SOURCE_REASONING"
_GRAPH = {
    "output": "point",
    "nodes": [{"id": "point", "inputs": ["input"], "body": "return p[0] / 2;"}],
}
_REFERENCE = "x // 2"
_TIME = "2026-01-02T12:00:00.000000Z"
_IDS = dict(winner="r1a1", rival="r1a2", support="r1a3", challenge="r1a4")


def _request(turn):
    return {
        "context": {
            "round": turn,
            "baseline": {"graph": deepcopy(_GRAPH), "evaluation": {}},
            "objective": {},
            "history": [],
            "parents": [{"id": "original"}],
        },
        "plan": {"model_instructions": "Evaluate the graph."},
    }


def _idea(mechanism, measurement):
    return {
        "action": "hypothesis",
        "parents": [],
        "nodes": ["point"],
        "focus": "point",
        "principle": "Integer division controls output bins.",
        "observation": _PRIVATE,
        "mechanism": mechanism,
        "model": "Predict the output bin as an integer formula.",
        "experiment": {
            k: v for k, v in measurement.items() if k not in ("parents", "purpose")
        },
        "assumption": "Discarding the observed boundary does not change the relevant bins.",
        "prediction": "The formula predicts output bins on the local grid.",
        "falsifier": "An input assigned a different bin rejects the model.",
    }


def _test(parent, alternative, *, limit=7, tolerance=0, reference=_REFERENCE):
    return {
        "action": "test",
        "parents": [parent],
        "node": "point",
        "purpose": "Compare quantization boundaries.",
        "bindings": {"x": "p[0]"},
        "signals": ["x"],
        "claim": {
            "variables": {"x": [0, limit]},
            "reference": reference,
            "alternative": alternative,
            "tolerance": tolerance,
        },
    }


def _program(parent, expression):
    return {
        "action": "program",
        "parents": [parent],
        "purpose": "Test independent predictions.",
        "tolerance": 1,
        "code": f"result = {expression}",
        "target": {
            "kind": "node",
            "node": "point",
            "variables": {"x": [0, 7]},
            "bindings": {"x": "p[0]"},
        },
    }


def _handoff():
    return {
        "action": "handoff",
        "parents": [_IDS["winner"], _IDS["support"]],
        "principle": "Preserve quantization bins.",
        "prediction": "Remove work in the equivalent form.",
        "risk": "Boundary behavior may differ outside the local domain.",
        "next_test": "Compare exactness and operation cost in development.",
        "selection": {**_IDS, "reason": _PRIVATE},
        "contract": {
            "family": "arithmetic",
            "expect": [{"node": "point", "change": "body"}],
        },
    }


def _packet(records, *, turn=1, config=_CONFIG):
    index = 1 + sum(row["id"].startswith(f"r{turn}a") for row in records)
    return lead.research_request(_request(turn), config, records, turn, index, {})


def _record(records, proposal, *, turn=1):
    result = lead.accept(_packet(records, turn=turn), proposal, records, {})
    records.append(result)
    return result


def _measurements(*, tolerance=0, alternative="x // 3", rival_limit=7):
    support = _test("r1a1", _REFERENCE, tolerance=tolerance)
    challenge = _test("r1a2", alternative, limit=rival_limit, tolerance=tolerance)
    return [
        _idea("retained low bit selects the output bin", support),
        _idea("coarser bins encode the same response", challenge),
        support,
        challenge,
    ]


def _actions(packet):
    return {
        option["properties"]["action"]["const"]
        for option in packet["response_schema"]["oneOf"]
    }


def _policy():
    return {
        **lead.policy_card(_CONFIG),
        "providers": {"lead": {"kind": "local", "fingerprint": "a" * 64}},
    }


def _guide(directory):
    key = "single-01"
    (directory / "groups" / key).mkdir(parents=True)
    state = {
        "protocolHash": "a" * 64,
        "deliveryId": "b" * 48,
        "taskCard": {
            "leadResearch": _policy(),
            "groups": [{"id": key, "strategy": "research"}],
            "budget": {"rounds": 1},
        },
        "events": [],
    }

    def event(kind, phase, **kwargs):
        state["events"].append({"kind": kind, "phase": phase, "at": _TIME, **kwargs})

    journal = SimpleNamespace(state=state, path=directory / "run.json", event=event)
    proposals = iter([*_measurements(), _handoff()])
    request = _request(1)
    assert lead.guide(
        request,
        _CONFIG,
        journal,
        key,
        lambda _: SimpleNamespace(propose=lambda _: next(proposals), usage={}),
    )
    return key, state, request


class ResearchDepthTests(unittest.TestCase):
    def test_deep_budget_and_normal_mode_opt_out(self):
        for config in (
            {**_CONFIG, "maxActionsPerRound": 4},
            {**_CONFIG, "depth": "invalid"},
            {**_CONFIG, "version": 1},
        ):
            with self.subTest(config=config), self.assertRaises(ValueError):
                lead.policy_card(config)
        config = {key: value for key, value in _CONFIG.items() if key != "depth"}
        packet = _packet([], config=config)
        self.assertNotIn("depth", packet["context"]["lab"])
        self.assertNotIn("focus", packet["response_schema"]["oneOf"][1]["properties"])

    def test_guide_seals_private_comparison_and_verifies_public_projection(self):
        with TemporaryDirectory() as temporary:
            directory = Path(temporary)
            key, state, request = _guide(directory)
            comparison = request["context"]["leadResearch"]["localComparison"]
            self.assertEqual(
                comparison["challenge"]["evidence"]["status"], "counterexample"
            )
            published = lead.verify_records(directory, state)[key]
            lead_evidence.validate_rounds(published, _policy(), complete=True)
            self.assertNotIn(_PRIVATE, json.dumps(published))
            self.assertIn(
                _PRIVATE,
                json.dumps(lead.verify_records(directory, state, private=True)),
            )
            self.assertEqual(
                published[0]["steps"][-1]["depth"], {"kind": "selection", **_IDS}
            )

            for mutation in (
                lambda steps: steps[1]["depth"].update(
                    mechanism=steps[0]["depth"]["mechanism"]
                ),
                lambda steps: steps[2]["depth"].update(panel="e" * 64),
                lambda steps: steps[1]["depth"].update(plan="e" * 64),
                lambda steps: steps[3]["depth"].update(plan="e" * 64),
                lambda steps: steps[3].update(source="declared_subproblem"),
                lambda steps: steps[3]["depth"].update(violations=0),
                lambda steps: steps[4]["depth"].update(challenge="r1a3"),
                lambda steps: steps[2].update(parents=["r1a2"]),
            ):
                altered = deepcopy(published)
                mutation(altered[0]["steps"])
                with self.subTest(mutation=mutation), self.assertRaises(ValueError):
                    lead_evidence.validate_rounds(altered, _policy(), complete=True)

            path = directory / "groups" / key / "lead-01-02.json"
            record = json.loads(path.read_text())
            record["proposal"]["mechanism"] = (
                "Edited after the private response was sealed."
            )
            path.write_text(json.dumps(record))
            with self.assertRaises(ValueError):
                lead.verify_records(directory, state)

    def test_both_models_can_pass_with_a_strict_measured_discriminator(self):
        records = []
        support = _program("r1a1", "x // 2")
        challenge = _program("r1a2", "x // 2 + 1")
        for proposal in [
            _idea("use the exact boundary", support),
            _idea("shift the boundary", challenge),
            support,
            challenge,
        ]:
            _record(records, proposal)
        self.assertTrue(
            all(r["evidence"]["status"] == "supported" for r in records[2:])
        )
        self.assertEqual(
            _packet(records)["context"]["lab"]["depth"]["eligibleSelections"], [_IDS]
        )
        for expected in (
            [{"node": "unrelated_stage", "change": "added"}],
            [{"node": "point", "change": "added"}],
            [{"node": "point", "change": "output"}],
        ):
            invalid = _handoff()
            invalid["contract"]["expect"] = expected
            with (
                self.subTest(expect=expected),
                self.assertRaisesRegex(ValueError, "focus"),
            ):
                _record(records, invalid)
        wrong = _handoff()
        wrong["parents"].append(_IDS["challenge"])
        wrong["contract"]["prototype"] = _IDS["challenge"]
        with self.assertRaisesRegex(ValueError, "winning measurement"):
            _record(records, wrong)
        rewrite = _handoff()
        rewrite["contract"]["expect"] = [
            {"node": "point", "change": "removed"},
            {"node": "new_stage", "change": "added"},
            {"node": "new_stage", "change": "output"},
        ]
        self.assertEqual(
            lead.accept(_packet(records), rewrite, records, {})["evidence"]["status"],
            "handed_off",
        )
        self.assertEqual(
            _record(records, _handoff())["evidence"]["status"], "handed_off"
        )

    def test_declared_incomparable_duplicate_and_nondiscriminating_tests_do_not_qualify(
        self,
    ):
        support = _test("r1a1", _REFERENCE)
        challenge = _test("r1a2", "x // 3")
        late_challenge = _test("r1a3", "x // 3")
        for proposals in (
            _measurements(alternative=_REFERENCE),
            _measurements(rival_limit=6),
            [*_measurements()[:3], _test("r1a2", "x // 4")],
            [*_measurements()[:3], _test("r1a2", "x // 3", reference="x")],
            [*_measurements()[:3], _test("r1a2", "x // 3", limit=2)],
            [
                _idea("same mechanism", support),
                _idea(" SAME   MECHANISM ", challenge),
                support,
                challenge,
            ],
            [
                _idea("one idea", support),
                support,
                _idea("invented after seeing the control", late_challenge),
                late_challenge,
            ],
        ):
            records = []
            for proposal in proposals:
                _record(records, proposal)
            with self.subTest(proposals=proposals):
                packet = _packet(records)
                self.assertEqual(_actions(packet), {"abstain"})
                self.assertEqual(
                    packet["context"]["lab"]["depth"]["wholeGraph"],
                    "pending_engineering_measurement",
                )
                with self.assertRaises(ValueError):
                    _record(records, _handoff())

    def test_relabelled_old_measurements_remain_stale_in_the_next_round(self):
        records = []
        for proposal in [*_measurements(), _handoff()]:
            _record(records, proposal)
        support = _test("r2a1", "(x // 2) + 0", tolerance=1)
        challenge = _test("r2a2", "(x // 3) + 0", tolerance=1)
        for proposal in (
            _idea("new wording for a prior exact model", support),
            _idea("new wording for a prior approximation", challenge),
            support,
            challenge,
        ):
            _record(records, proposal, turn=2)
        self.assertEqual(_actions(_packet(records, turn=2)), {"abstain"})
        abstain = _record(
            records,
            {"action": "abstain", "parents": [], "reason": "Only duplicate evidence."},
            turn=2,
        )
        self.assertEqual(abstain["evidence"]["status"], "abstained")

    def test_prior_ideas_can_be_compared_on_a_fresh_numeric_panel(self):
        records = []
        for proposal in [*_measurements(), _handoff()]:
            _record(records, proposal)
        support = _test("r2a1", _REFERENCE, limit=15)
        challenge = _test("r2a2", "x // 3", limit=15)
        for proposal in (
            _idea("retained low bit selects the output bin", support)
            | {"parents": ["r1a1"]},
            _idea("coarser bins encode the same response", challenge)
            | {"parents": ["r1a2"]},
            support,
            challenge,
        ):
            _record(records, proposal, turn=2)
        packet = _packet(records, turn=2)
        self.assertEqual(
            packet["context"]["lab"]["depth"]["eligibleSelections"],
            [dict(winner="r2a1", rival="r2a2", support="r2a3", challenge="r2a4")],
        )

    def test_unused_prior_registrations_require_current_ideas_and_fresh_measurements(
        self,
    ):
        records = []
        old_support = _test("r1a1", _REFERENCE, limit=15)
        old_challenge = _test("r1a2", "x // 3", limit=15)
        for proposal in (
            _idea("retain the integer quantization boundary", old_support),
            _idea("coarser bins encode the response", old_challenge),
            {"action": "abstain", "parents": [], "reason": "No experiment was run."},
        ):
            _record(records, proposal)

        def progress(turn):
            return _packet(records, turn=turn)["context"]["lab"]["depth"]

        self.assertEqual(
            progress(2)["gap"], "competing_mechanisms_on_shared_source_node"
        )
        for proposal in (old_support, old_challenge):
            result = _record(records, proposal, turn=2)
            self.assertIn(result["evidence"]["status"], ("supported", "counterexample"))
        self.assertEqual(progress(2)["eligibleSelections"], [])
        self.assertEqual(
            progress(2)["gap"], "competing_mechanisms_on_shared_source_node"
        )
        old_selection = dict(
            winner="r1a1", rival="r1a2", support="r2a1", challenge="r2a2"
        )
        with self.assertRaises(ValueError):
            _record(
                records,
                _handoff()
                | {
                    "parents": ["r1a1", "r2a1"],
                    "selection": {**old_selection, "reason": "The old winner fit."},
                },
                turn=2,
            )
        _record(
            records,
            {"action": "abstain", "parents": [], "reason": "No current registration."},
            turn=2,
        )

        support = _test("r3a1", _REFERENCE, limit=31)
        challenge = _test("r3a2", "x // 3", limit=31)
        _record(
            records,
            _idea("retain the integer quantization boundary", support)
            | {"parents": ["r1a1", "r2a1"]},
            turn=3,
        )
        self.assertEqual(
            progress(3)["gap"], "competing_mechanisms_on_shared_source_node"
        )
        _record(
            records,
            _idea("coarser bins encode the response", challenge)
            | {"parents": ["r1a2", "r2a2"]},
            turn=3,
        )
        self.assertEqual(
            progress(3)["gap"],
            "fresh_source_comparison_with_discriminating_measurement",
        )
        for proposal in (support, challenge):
            _record(records, proposal, turn=3)
        selection = dict(winner="r3a1", rival="r3a2", support="r3a3", challenge="r3a4")
        self.assertEqual(progress(3)["eligibleSelections"], [selection])
        result = _record(
            records,
            _handoff()
            | {
                "parents": ["r3a1", "r3a3"],
                "selection": {**selection, "reason": "The fresh winner fit."},
            },
            turn=3,
        )
        self.assertEqual(result["evidence"]["status"], "handed_off")

    def test_enabled_development_intervention_projects_only_challenge_results(self):
        replay = {
            "action": "intervene",
            "spec": {"replay": "fixture", "prediction": "x"},
        }
        evidence = {
            "status": "counterexample",
            "source": "development_intervention",
            "source_node": "point",
            "observation_node": "output",
            "panel": "a" * 64,
            "domain": "b" * 64,
            "checked": 8,
            "tolerance": 1,
            "max_error": 7,
            "violations": 2,
            "splits": {
                "challenge": {
                    "rows": 4,
                    "max_error": 2,
                    "violating_rows": 1,
                    "sum_residual": 2,
                    "sum_absolute_error": 2,
                }
            },
        }
        result = research_depth.projection(replay, evidence)
        self.assertEqual(
            (result["maxError"], result["rows"], result["violations"]), (2, 4, 1)
        )
        self.assertTrue(
            research_depth.valid_projection(
                {
                    "action": "intervene",
                    "source": evidence["source"],
                    "status": evidence["status"],
                    "checked": evidence["checked"],
                    "depth": result,
                }
            )
        )
        evidence["splits"]["challenge"].update(max_error=1, violating_rows=0)
        reading = research_depth.projection(replay, evidence)
        self.assertEqual(reading["violations"], 0)
