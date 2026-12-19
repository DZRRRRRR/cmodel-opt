"""Test lead research decisions and published evidence with synthetic data."""

from copy import deepcopy
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace

import unittest
from unittest.mock import patch

from ispopt.workflow import autonomous, lead, lead_evidence, operations


_PRIVATE = "PRIVATE_HOLDOUT_FIXTURE"
_SOURCE = "return (p[1] + 2) / 4 - (p[0] + 2) / 4;"
_REFERENCE = "(y + 2) // 4 - (x + 2) // 4"
_CONFIG = {
    "version": 1,
    "brief": "Retain the rounded difference.",
    "lead": "openai-compatible",
    "reviewer": "local",
    "maxActionsPerRound": 8,
    "developmentProbes": True,
}
_TIME = "2026-01-02T12:00:00.000000Z"


def _request(turn):
    return {
        "plan": {
            "development_memory": {"metric": "PUBLIC_DEVELOPMENT_MEMORY"},
            "model_instructions": "Keep the evaluation gates.",
        },
        "context": {
            "round": turn,
            "baseline": {
                "graph": {
                    "output": "point",
                    "nodes": [{"id": "point", "inputs": ["x", "y"], "body": _SOURCE}],
                },
                "evaluation": {"passes": True, "exact": True},
            },
            "objective": {},
            "history": [{"id": "c001", "cost": 20}] if turn > 1 else [],
            "parents": [{"id": "original"}],
            "holdout": _PRIVATE,
        },
    }


def _local_trace():
    names = ["input_delta", "region", "original_output"]
    return {
        "objective": {"information_columns": names},
        "baseline": {
            "passes": True,
            "exact": True,
            "diagnostics": {
                "information_trace": {
                    "version": 1,
                    "columns": names,
                    "rows": [[34567891, 0, 0], [34567891, 1, 5]],
                }
            },
        },
        "holdout": _PRIVATE,
    }


def _packet(records, *, turn=1, index=None, config=None, local=None):
    if index is None:
        index = 1 + sum(r["id"].startswith(f"r{turn}a") for r in records)
    return lead.research_request(
        _request(turn),
        _CONFIG if config is None else config,
        records,
        turn,
        index,
        {} if local is None else local,
    )


def _actions(packet):
    return {
        branch["properties"]["action"]["const"]
        for branch in packet["response_schema"]["oneOf"]
    }


def _perform(records, proposal, *, turn=1, local=None, config=None):
    packet = _packet(records, turn=turn, local=local, config=config)
    result = lead.accept(packet, proposal, records, {} if local is None else local)
    records.append(result)
    return result


def _hypothesis(*parents):
    return {
        "action": "hypothesis",
        "parents": list(parents),
        "nodes": ["point"],
        "principle": "Retain only the information used in quantization.",
        "prediction": "A residue can retain the rounding boundary.",
        "falsifier": "Equal visible information gives different rounded outputs.",
    }


def _test(*parents, reference=_REFERENCE, alternative=_REFERENCE, signals=None):
    return {
        "action": "test",
        "parents": list(parents),
        "purpose": "Check the retained rounding information against the original.",
        "node": "point",
        "bindings": {"x": "p[0]", "y": "p[1]"},
        "claim": {
            "variables": {"x": [0, 7], "y": [0, 7]},
            "reference": reference,
            "alternative": alternative,
            "tolerance": 0,
        },
        "signals": ["x", "y"] if signals is None else signals,
    }


def _handoff(*parents):
    return {
        "action": "handoff",
        "parents": list(parents),
        "principle": "Store reduced input state.",
        "prediction": "Peak buffer bits drop.",
        "risk": "Quantization boundary may shift.",
        "next_test": "Measure peak buffer bits and compare rounding boundary behavior.",
    }


def _review(*parents):
    return {
        "action": "review",
        "parents": list(parents),
        "question": "Does this representation retain the boundary conditions?",
    }


def _critique(*parents):
    return {
        "action": "critique",
        "parents": list(parents),
        "verdict": "challenge",
        "reason": "A suppressed residue can affect the output.",
        "next_test": "Compare inputs immediately below and above a rounding boundary.",
    }


def _policy(limit=8, *, probes=True):
    return {
        **lead.policy_card(
            {**_CONFIG, "maxActionsPerRound": limit, "developmentProbes": probes}
        ),
        "providers": {
            "lead": {"kind": "openai-compatible", "fingerprint": "a" * 64},
            "reviewer": {"kind": "local", "fingerprint": "b" * 64},
        },
    }


def _step(
    turn, index, action, status, *parents, role="lead", checked=None, source=None
):
    return {
        "index": index,
        "id": f"r{turn}a{index}",
        "role": role,
        "action": action,
        "parents": list(parents),
        "status": status,
        "checked": checked,
        "source": source,
        "startedAt": _TIME,
        "endedAt": _TIME,
        "durationMs": 0,
        "usage": {"outputTokens": 9},
        "requestHash": "c" * 64,
        "responseHash": "d" * 64,
    }


def _report(turn, *steps, stop="handoff", selected=()):
    return {
        "round": turn,
        "steps": list(steps),
        "selected": list(selected),
        "stop": stop,
    }


def _candidate(identifier, turn, parent, *, status="scored", cost=None, error=None):
    return {
        "id": identifier,
        "round": turn,
        "parent": parent,
        "status": status,
        "category": "exact" if status == "scored" else "error",
        "evaluation": {"cost": cost, "error": {"max": error}},
    }


class LeadTests(unittest.TestCase):
    def test_local_provider_subprocess_receives_only_its_role_configuration(self):
        names = (
            "ISPOPT_LEAD_MARKER",
            "ISPOPT_REVIEWER_MARKER",
            "ISPOPT_OPENAI_API_KEY",
            "WORKFLOW_TEST_MARKER",
        )
        child = (
            "import json, os; "
            f"print(json.dumps({{name: os.environ.get(name) for name in {names!r}}}))"
        )
        command = json.dumps([sys.executable, "-c", child])
        env = {
            "ISPOPT_PROVIDER_COMMAND": command,
            "ISPOPT_LEAD_PROVIDER_COMMAND": command,
            "ISPOPT_REVIEWER_PROVIDER_COMMAND": command,
            "ISPOPT_LEAD_MARKER": "lead-only",
            "ISPOPT_REVIEWER_MARKER": "reviewer-only",
            "ISPOPT_OPENAI_API_KEY": "engineering-only",
            "WORKFLOW_TEST_MARKER": "shared",
        }
        with patch.dict(os.environ, env, clear=True):
            for role, lead_value, reviewer_value, engineering_value in (
                ("lead", "lead-only", None, None),
                ("reviewer", None, "reviewer-only", None),
                (None, None, None, "engineering-only"),
            ):
                with self.subTest(role=role):
                    provider, identity = autonomous._provider("local", role=role)
                    assert provider.propose({}) == dict(
                        zip(
                            names,
                            (lead_value, reviewer_value, engineering_value, "shared"),
                        )
                    )
                    expected = {"kind", "fingerprint"}
                    if role is not None:
                        expected.add("strategyFingerprint")
                    assert set(identity) == expected

    def test_doctor_requires_separate_role_config_and_reports_only_fingerprints(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        target = Path(temp.name) / "project"
        operations.scaffold(target)
        manifest = target / "project.json"
        config = json.loads(manifest.read_text())
        config.update(strategy="research", leadResearch=_CONFIG)
        manifest.write_text(json.dumps(config))
        command = json.dumps(
            [sys.executable, "-c", "raise SystemExit('DOCTOR_MUST_NOT_RUN')"]
        )
        key_name = "ISPOPT_LEAD_OPENAI_API_KEY"
        environment = {
            "ISPOPT_PROVIDER_COMMAND": command,
            "ISPOPT_OPENAI_URL": "https://10.0.0.8/v1/chat/completions",
            "ISPOPT_OPENAI_MODEL": "general-model",
            "ISPOPT_OPENAI_API_KEY": "engineering-secret",
            "ISPOPT_LEAD_OPENAI_URL": "https://10.0.0.9/v1/chat/completions",
            "ISPOPT_LEAD_OPENAI_MODEL": "frozen-lead-model",
            "ISPOPT_REVIEWER_PROVIDER_COMMAND": command,
        }
        with patch.dict(os.environ, environment, clear=True):
            missing = operations.doctor(manifest, "local")
            assert "invalid_research_provider" in {
                item["code"] for item in missing["blockers"]
            }
            assert missing["provider"]["state"] == "configured"
            os.environ[key_name] = "lead-secret"
            ready = operations.doctor(manifest, "local")
            frozen = autonomous._research_card(_CONFIG)
            assert ready["project"]["leadResearch"]["providers"] == frozen["providers"]
            assert set(frozen["providers"]) == {"lead", "reviewer"}
            for identity in frozen["providers"].values():
                assert set(identity) == {"kind", "fingerprint", "strategyFingerprint"}
            assert "invalid_research_provider" not in {
                item["code"] for item in ready["blockers"]
            }
            serialized = json.dumps([missing, ready, frozen])
            for hidden in (
                "10.0.0.8",
                "10.0.0.9",
                "engineering-secret",
                "lead-secret",
                "DOCTOR_MUST_NOT_RUN",
                "frozen-lead-model",
                _CONFIG["brief"],
            ):
                with self.subTest(hidden=hidden):
                    assert hidden not in serialized

            os.environ[key_name] = "rotated-lead-secret"
            assert autonomous._research_card(_CONFIG) == frozen
            os.environ["ISPOPT_LEAD_OPENAI_MODEL"] = "changed-lead-model"
            changed = autonomous._research_card(_CONFIG)
            assert changed["providers"]["lead"] != frozen["providers"]["lead"]
            assert changed["providers"]["reviewer"] == frozen["providers"]["reviewer"]
            journal = SimpleNamespace(state={"taskCard": {"leadResearch": frozen}})
            guided = autonomous.GuidedProvider(None, journal, "single-01", None)
            with self.assertRaisesRegex(autonomous.Blocked, "provider_changed"):
                guided._fresh_provider("lead")

    def test_engineering_feedback_compares_actual_parent_and_preserves_unmeasured(self):
        records = []
        idea = _perform(records, _hypothesis())
        first = _perform(
            records,
            _handoff(idea["id"])
            | {"forecast": {"metric": "total_delta", "at_most": -10}},
        )
        second = _perform(
            records,
            _handoff(idea["id"])
            | {"forecast": {"metric": "total_delta", "at_most": -10}},
            turn=2,
        )
        incoming = _request(3)
        context = incoming["context"]
        context["baseline"]["evaluation"]["cost"] = 100
        context["history"] = [
            _candidate("c001", 1, "original", cost=70),
            _candidate("c002", 2, "c001", cost=65),
            _candidate("c003", 2, "original", cost=65),
            _candidate("c004", 2, "c001", cost=20, status="error"),
            _candidate("c005", 2, "unavailable", cost=20),
            _candidate("c006", 3, "c001", cost=10),
        ]
        packet = lead.research_request(incoming, _CONFIG, records, 3, 1, {})
        feedback = packet["context"]["lab"]["engineering"]
        assert [
            (
                item["handoff"],
                item["candidate"],
                item["parent"],
                item["actual"],
                item["verdict"],
            )
            for item in feedback
        ] == [
            (first["id"], "c001", "original", -30, "met"),
            (second["id"], "c002", "c001", -5, "missed"),
            (second["id"], "c003", "original", -35, "met"),
            (second["id"], "c004", "c001", None, "unmeasured"),
            (second["id"], "c005", "unavailable", None, "unmeasured"),
        ]

    def test_forecast_is_optional_and_limits_absolute_error_and_resource_delta(self):
        records = []
        idea = _perform(records, _hypothesis())
        invalid_forecasts = [
            {"metric": "cost", "at_most": 1},
            {"metric": "max_error", "at_most": True},
            {"metric": "max_error", "at_most": float("inf")},
            {"metric": "max_error", "at_most": 2, "private": _PRIVATE},
        ]
        for forecast in invalid_forecasts:
            with self.subTest(forecast=forecast), self.assertRaises(ValueError):
                _perform(records, _handoff(idea["id"]) | {"forecast": forecast})
        _perform(records, _handoff(idea["id"]))
        _perform(
            records,
            _handoff(idea["id"]) | {"forecast": {"metric": "max_error", "at_most": 2}},
            turn=2,
        )
        _perform(
            records,
            _handoff(idea["id"])
            | {"forecast": {"metric": "memory_delta", "at_most": -5}},
            turn=3,
        )
        context = _request(4)["context"]
        no_forecast = _candidate("c001", 1, "original", error=3)
        absolute_error = _candidate("c002", 2, "c001", error=3)
        absolute_error["evaluation"]["diagnostics"] = {
            "resource_components": {"memory": 20}
        }
        resource = _candidate("c003", 3, "c002")
        resource["evaluation"]["diagnostics"] = {"resource_components": {"memory": 15}}
        context["history"] = [no_forecast, absolute_error, resource]
        feedback = lead.engineering_feedback(context, records)
        assert [(item["actual"], item["verdict"]) for item in feedback] == [
            (None, "no_forecast"),
            (3, "missed"),
            (-5, "met"),
        ]

    def test_action_schema_reserves_final_action_and_role(self):
        records = []
        assert _actions(_packet(records)) == {
            "abstain",
            "hypothesis",
            "test",
            "probe",
            "program",
        }
        idea = _perform(records, _hypothesis())
        assert idea["role"] == "lead"
        assert _actions(_packet(records, index=6)) == {
            "abstain",
            "hypothesis",
            "test",
            "probe",
            "program",
            "review",
            "handoff",
        }
        assert "review" not in _actions(_packet(records, index=7))
        assert _actions(_packet(records, index=8)) == {"abstain", "handoff"}
        review = _perform(records, _review(idea["id"]))
        assert _actions(_packet(records)) == {"critique"}
        with self.assertRaises(ValueError):
            _perform(records, _critique(idea["id"]))
        critique = _perform(records, _critique(review["id"]))
        assert critique["role"] == "reviewer"
        assert critique["evidence"]["status"] == "challenged"
        for record in (idea, review, critique):
            with self.assertRaises(ValueError):
                _perform(records, _handoff(record["id"]))
        revised = _perform(records, _hypothesis(idea["id"], critique["id"]))
        assert (
            _perform(records, _handoff(revised["id"]))["evidence"]["status"]
            == "handed_off"
        )

    def test_causal_parents_must_already_exist_and_be_unique(self):
        for parents in [("r1a2",), ("r2a1",), ("r1a1", "r1a1")]:
            with self.subTest(parents=parents):
                records = [_perform([], _hypothesis())]
                with self.assertRaises(ValueError):
                    _perform(records, _hypothesis(*parents))

    def test_causal_chain_can_revise_previous_round(self):
        records = []
        idea = _perform(records, _hypothesis())
        _perform(records, _handoff(idea["id"]))
        next_idea = _perform(records, _hypothesis(idea["id"]), turn=2)
        assert next_idea["id"] == "r2a1"
        assert next_idea["proposal"]["parents"] == ["r1a1"]
        assert _perform(records, _handoff(next_idea["id"]), turn=2)["id"] == "r2a2"

    def test_model_formula_must_match_original_even_when_self_check_passes(self):
        records = []
        idea = _perform(records, _hypothesis())
        wrong = "y - x"
        measured = _perform(
            records, _test(idea["id"], reference=wrong, alternative=wrong)
        )
        evidence = measured["evidence"]
        assert evidence["arithmetic"]["status"] == "exhaustive_domain"
        assert evidence["source"]["status"] == "reference_mismatch"
        assert evidence["status"] == "counterexample"
        for record in (idea, measured):
            with self.assertRaises(ValueError):
                _perform(records, _handoff(record["id"]))
        verified = _perform(records, _test(measured["id"]))
        assert verified["evidence"]["source"]["status"] == "source_exhaustive"
        assert verified["evidence"]["status"] == "supported"
        assert (
            _perform(records, _handoff(verified["id"]))["evidence"]["status"]
            == "handed_off"
        )

    def test_true_formula_still_requires_sufficient_signals(self):
        evidence = _perform([], _test(signals=["y - x"]))["evidence"]
        assert evidence["source"]["status"] == "source_exhaustive"
        assert evidence["arithmetic"]["status"] == "exhaustive_domain"
        assert evidence["representation"]["status"] == "information_loss"
        assert evidence["status"] == "counterexample"

    def test_probe_does_not_pass_when_slice_hides_full_table_violation(self):
        records = []
        local = _local_trace()
        idea = _perform(records, _hypothesis())
        packet = _packet(records, local=local)
        public = json.dumps(packet)
        assert _PRIVATE not in public
        assert "information_trace" not in public
        assert '"rows": [[34567891, 0, 0]' not in public

        measured = _perform(
            records,
            {
                "action": "probe",
                "parents": [idea["id"]],
                "purpose": "Check whether equal deltas imply equal outputs in region zero.",
                "spec": {
                    "kind": "collisions",
                    "bindings": {"x": "input_delta", "y": "region"},
                    "expressions": ["x"],
                    "where": [{"left": "y", "operator": "eq", "right": "0"}],
                },
            },
            local=local,
        )
        evidence = measured["evidence"]
        assert evidence["slice_hides_violations"]
        assert evidence["selected"]["violating_keys"] == 0
        assert evidence["full"]["violating_keys"] == 1
        assert evidence["status"] == "counterexample"
        with self.assertRaises(ValueError):
            _perform(records, _handoff(idea["id"]), local=local)

    def test_public_evidence_accepts_cross_round_revision_and_partial_probe_error(self):
        first = _report(
            1,
            _step(1, 1, "hypothesis", "recorded"),
            _step(1, 2, "probe", "unavailable", "r1a1", checked=1),
            _step(1, 3, "handoff", "handed_off", "r1a1"),
            selected=["r1a1"],
        )
        later = _report(
            2,
            _step(
                2,
                1,
                "test",
                "counterexample",
                "r1a1",
                checked=64,
                source="reference_mismatch",
            ),
            _step(2, 2, "hypothesis", "recorded", "r2a1"),
            _step(2, 3, "handoff", "handed_off", "r2a2"),
            selected=["r2a2"],
        )
        lead_evidence.validate_rounds([first, later], _policy(), complete=True)

        modified = deepcopy(later)
        modified["steps"][-1]["parents"] = ["r1a1"]
        modified["selected"] = ["r1a1"]
        with self.assertRaises(ValueError):
            lead_evidence.validate_rounds([first, modified], _policy(), complete=True)

    def test_public_evidence_rejects_oversubscribing_action_budget(self):
        steps = [
            _step(1, 1, "hypothesis", "recorded"),
            _step(1, 2, "review", "review_requested", "r1a1"),
            _step(1, 3, "critique", "endorsed", "r1a2", role="reviewer"),
        ]
        with self.assertRaises(ValueError):
            lead_evidence.validate_rounds(
                [_report(1, *steps, stop="step_limit")], _policy(3)
            )

    def test_public_evidence_rejects_probe_readings_when_disabled(self):
        for status, checked, source in [
            ("supported", 1, "development_trace"),
            ("counterexample", 1, "development_trace"),
            ("unavailable", 1, None),
        ]:
            with self.subTest(status=status, checked=checked, source=source):
                report = _report(
                    1,
                    _step(1, 1, "probe", status, checked=checked, source=source),
                    _step(1, 2, "abstain", "abstained"),
                    stop="abstained",
                )
                with self.assertRaises(ValueError):
                    lead_evidence.validate_rounds([report], _policy(probes=False))

    def test_public_evidence_rejects_inconsistent_or_private_fields(self):
        for corrupt in [
            lambda steps: steps[0].update(evidence={"raw_trace": _PRIVATE}),
            lambda steps: steps[0].update(requestHash="not a digest"),
            lambda steps: steps[0].update(id="r2a1"),
            lambda steps: steps[0].update(parents=["r1a3"]),
            lambda steps: steps[1].update(source="reference_mismatch"),
            lambda steps: steps[1].update(source="source_sampled"),
            lambda steps: steps[1].update(checked=True),
            lambda steps: steps[2].update(role="reviewer"),
            lambda steps: steps[2].update(parents=["r1a1"]),
        ]:
            with self.subTest(corrupt=corrupt):
                report = _report(
                    1,
                    _step(1, 1, "hypothesis", "recorded"),
                    _step(
                        1,
                        2,
                        "test",
                        "supported",
                        "r1a1",
                        checked=64,
                        source="source_exhaustive",
                    ),
                    _step(1, 3, "handoff", "handed_off", "r1a2"),
                    selected=["r1a2"],
                )
                lead_evidence.validate_rounds([report], _policy(), complete=True)
                corrupt(report["steps"])
                with self.assertRaises(ValueError):
                    lead_evidence.validate_rounds([report], _policy(), complete=True)

    def test_guide_publishes_only_projection_and_detects_modified_private_record(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        tmp_path = Path(directory.name)
        key = "single-01"
        group = tmp_path / "groups" / key
        group.mkdir(parents=True)
        local = _local_trace()
        ledger = {**local, "baseline": {"evaluation": local["baseline"]}}
        (group / "state.json").write_text(json.dumps(ledger))
        state = {
            "protocolHash": "a" * 64,
            "deliveryId": "b" * 48,
            "taskCard": {
                "leadResearch": _policy(),
                "groups": [{"id": key, "strategy": "research"}],
                "budget": {"rounds": 2},
            },
            "events": [],
        }

        def event(kind, phase, **kwargs):
            state["events"].append(
                {"kind": kind, "phase": phase, "at": _TIME, **kwargs}
            )

        journal = SimpleNamespace(state=state, path=tmp_path / "run.json", event=event)
        proposal = _hypothesis() | {"principle": "PRIVATE_NOTEBOOK_PROPOSAL"}
        outputs = iter(
            [proposal, _handoff("r1a1"), _hypothesis("r1a1"), _handoff("r2a1")]
        )
        packets = []

        def propose(packet):
            packets.append(deepcopy(packet))
            return next(outputs)

        def provider(role):
            assert role == "lead"
            return SimpleNamespace(propose=propose, usage={"outputTokens": 3})

        first = _request(1)
        assert lead.guide(first, _CONFIG, journal, key, provider)
        assert first["context"]["leadResearch"]["selected"] == ["r1a1"]
        assert len(packets) == 2
        resumed = _request(1)
        assert lead.guide(resumed, _CONFIG, journal, key, provider)
        assert resumed["context"]["leadResearch"]["selected"] == ["r1a1"]
        assert len(packets) == 2
        changed = _request(1)
        changed["context"]["baseline"]["graph"]["nodes"][0]["body"] = "return 1;"
        with self.assertRaises(ValueError):
            lead.guide(changed, _CONFIG, journal, key, provider)
        assert len(packets) == 2
        assert _PRIVATE not in json.dumps(packets)
        assert "information_trace" not in json.dumps(packets)
        assert packets[0]["context"]["lab"]["tools"]["probe"]["available"] is True
        event("provider_attempt", "search", group=key, round=1, plan=first["plan"])

        second = _request(2)
        assert lead.guide(second, _CONFIG, journal, key, provider)
        assert second["context"]["leadResearch"]["selected"] == ["r2a1"]
        assert packets[2]["context"]["development"]["history"] == [
            {"id": "c001", "cost": 20}
        ]

        public = lead.verify_records(tmp_path, state)
        assert "PRIVATE_NOTEBOOK_PROPOSAL" not in json.dumps(public)
        assert "PRIVATE_NOTEBOOK_PROPOSAL" in json.dumps(
            lead.verify_records(tmp_path, state, private=True)
        )
        lead_evidence.validate_rounds(public[key], _policy(), complete=True)

        invalid_state = deepcopy(state)
        dispatch = next(
            event
            for event in invalid_state["events"]
            if event["kind"] == "provider_attempt"
        )
        dispatch["plan"]["leadResearch"]["selected"] = ["r1a3"]
        with self.assertRaises(ValueError):
            lead.verify_records(tmp_path, invalid_state)

        path = group / "lead-01-01.json"
        record = json.loads(path.read_text())
        record["proposal"]["principle"] = "Modified after dispatch."
        path.write_text(json.dumps(record))
        with self.assertRaises(ValueError):
            lead.verify_records(tmp_path, state)
