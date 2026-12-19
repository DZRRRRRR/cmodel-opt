"""Exercise trusted synthetic development replays through the workflow boundary."""

from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from ispopt.explore.engine import fingerprint, read_json
from ispopt.workflow import (
    development_panel,
    lab_experiment,
    lead,
    lead_evidence,
    runtime,
)
from ispopt.workflow.autonomous import _round_evidence
from ispopt.workflow.experiment import DirectEngine
from ispopt.workflow.project import Project

from test_workflow_development_panel import GRAPH, _opaque, _raw, _spec


_CONFIG = {
    "version": 2,
    "brief": "Distinguish two local mechanisms with development replay.",
    "lead": "local",
    "depth": "deep",
    "maxActionsPerRound": 5,
    "developmentInterventions": True,
}
_GROUP = "single-01"


def _evaluation():
    raw = _raw()
    rows = raw["panels"][0]["rows"]
    rows.extend(
        dict(row, point=_opaque(100 + index)) for index, row in enumerate(rows[:])
    )
    return {
        "passes": True,
        "exact": True,
        "cost": 16,
        "error": {"mae": 0, "p99": 0, "max": 0},
        "diagnostics": {development_panel.DIAGNOSTIC: development_panel.seal(raw)},
    }


def _worker(evaluation=None):
    evaluation = _evaluation() if evaluation is None else evaluation
    return SimpleNamespace(
        name="synthetic-development-replay",
        objective={},
        baseline=lambda: (deepcopy(GRAPH), deepcopy(evaluation)),
        normalize=deepcopy,
        identity=lambda: {"fixture": "synthetic"},
    )


def _hypothesis(mechanism, prediction):
    return {
        "action": "hypothesis",
        "parents": [],
        "nodes": ["coarse"],
        "focus": "coarse",
        "observation": "The original source contributes to the final pixel.",
        "mechanism": mechanism,
        "model": mechanism,
        "assumption": "The replay keeps the other inputs fixed.",
        "principle": "Removing the source gives a measurable change.",
        "prediction": "The local panel can distinguish the mechanisms.",
        "falsifier": "A larger residual on the same measured challenge.",
        "experiment": {"action": "intervene", "spec": _spec(prediction)},
    }


def _intervention(prediction, parent):
    return {
        "action": "intervene",
        "purpose": "Compare the prediction to measured output changes.",
        "parents": [parent],
        "spec": _spec(prediction),
    }


class _Journal:
    def __init__(self, directory):
        self.path = directory / "autonomous.json"
        self.state = {
            "protocolHash": "a" * 64,
            "deliveryId": "b" * 64,
            "taskCard": {
                "leadResearch": lead.policy_card(_CONFIG)
                | {
                    "providers": {"lead": {"kind": "local", "fingerprint": "c" * 64}},
                },
                "groups": [{"id": _GROUP, "strategy": "research"}],
                "budget": {"rounds": 1},
            },
            "events": [],
        }

    def event(self, kind, phase, **data):
        self.state["events"].append(
            {"kind": kind, "phase": phase, "at": runtime.utc_now(), **data}
        )


class PanelIntegrationTests(unittest.TestCase):
    def setUp(self):
        workdir = TemporaryDirectory()
        self.addCleanup(workdir.cleanup)
        self.root = Path(workdir.name)

    def _run_state(self):
        worker = _worker()
        checked = runtime.CheckedAdapter(
            worker, {"mode": "sandbox"}, development_interventions=True
        )
        # Freeze a real Engine ledger and build the direct packet from the same private
        # checked baseline used by the lead, using a synthetic offline worker.
        engine = DirectEngine(
            self.root / "groups" / _GROUP,
            checked,
            lambda _: {"model_instructions": "Develop a verified implementation."},
        )
        engine.init(rounds=1, batch=1)
        local = lead._local_data(self.root, _GROUP, _CONFIG)
        return engine.ask(), local

    def _assert_no_rows(self, value):
        rendered = json.dumps(value)
        for needle in (
            '"development_interventions"',
            '"predicted_effect"',
            '"observed_effect"',
            '"original": 500',
            '"changed"',
            '"witness"',
            '"worst"',
            '"' + _opaque(31) + '"',
        ):
            self.assertTrue(
                needle not in rendered, f"private replay field leaked: {needle}"
            )

    def test_projects_load_replay_adapter_only_after_explicit_opt_in(self):
        config = {
            "version": 1,
            "mode": "single",
            "intent": "smoke",
            "adapter": "matf-arch",
            "assets": "matf-arch-v1",
            "strategy": "research",
            "budget": {"rounds": 1, "batch": 1, "repeats": 1},
            "selection": "exact-preferred",
            "leadResearch": _CONFIG,
        }
        approved = Project(config, self.root)
        opted_out = {
            key: value
            for key, value in _CONFIG.items()
            if key != "developmentInterventions"
        }
        ordinary = Project(config | {"leadResearch": opted_out}, self.root)
        self.assertTrue(
            approved.load_adapter(trust_plugin=False).development_interventions
        )
        self.assertFalse(
            ordinary.load_adapter(trust_plugin=False).development_interventions
        )
        for invalid in (1, "true"):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                Project(
                    config
                    | {"leadResearch": _CONFIG | {"developmentInterventions": invalid}},
                    self.root,
                )
        with (
            patch("ispopt.workflow.worker.WorkerAdapter", return_value=_worker()),
        ):
            manager = runtime.ManagedExperiment(
                self.root / "managed", {"mode": "sandbox"}
            )
            self.assertTrue(
                manager._load_adapter(
                    approved, trust_plugin=False
                ).development_interventions
            )
            self.assertFalse(
                manager._load_adapter(
                    ordinary, trust_plugin=False
                ).development_interventions
            )

    def test_checked_adapter_validates_replayed_baseline_integrity(self):
        worker = _worker()
        adapter = runtime.CheckedAdapter(
            worker, {"mode": "sandbox"}, development_interventions=True
        )
        graph, evaluation = worker.baseline()
        with patch.object(worker, "baseline", wraps=worker.baseline) as baseline:
            self.assertEqual(adapter.baseline(), (graph, evaluation))
            self.assertEqual(baseline.call_count, 2)
        alternate = _raw()
        alternate["panels"][0]["rows"][0]["changed"] = 300
        evaluation["diagnostics"][development_panel.DIAGNOSTIC] = (
            development_panel.seal(alternate)
        )
        with (
            patch.object(
                worker, "baseline", side_effect=[worker.baseline(), (graph, evaluation)]
            ),
            self.assertRaisesRegex(runtime.EvidenceError, "reproduction mismatch"),
        ):
            adapter.baseline()

        for invalid in ("stale digest", "wrong graph"):
            graph, evaluation = worker.baseline()
            if invalid == "stale digest":
                evaluation["diagnostics"][development_panel.DIAGNOSTIC]["panels"][0][
                    "rows"
                ][0]["changed"] = 0
            else:
                graph["version"] = 2
            with (
                self.subTest(invalid=invalid),
                patch.object(worker, "baseline", return_value=(graph, evaluation)),
                self.assertRaisesRegex(
                    runtime.EvidenceError,
                    "invalid frozen development intervention panel",
                ),
            ):
                adapter.baseline()

    def test_authorized_lead_rejects_stale_or_substitute_local_evidence(self):
        direct, local = self._run_state()
        self._assert_no_rows(direct)
        self.assertEqual(lead._local_data(self.root, _GROUP, {}), {})
        self.assertIn(development_panel.DIAGNOSTIC, local["baseline"]["diagnostics"])
        packet = lead.research_request(direct, _CONFIG, [], 1, 1, local)
        self.assertTrue(
            packet["context"]["lab"]["tools"]["developmentReplay"]["available"]
        )
        self._assert_no_rows(packet)
        contaminated = deepcopy(direct)
        diagnostics = local["baseline"]["diagnostics"]
        contaminated["context"]["baseline"]["evaluation"]["diagnostics"] = diagnostics
        contaminated["context"]["objective"]["development_interventions"] = diagnostics
        contaminated["plan"]["development_memory"] = diagnostics
        self._assert_no_rows(
            lead.research_request(contaminated, _CONFIG, [], 1, 1, local)
        )
        proposal = _intervention("-x", "r1a1") | {"parents": []}
        ordinary = _CONFIG | {"developmentInterventions": False}
        denied = lead.research_request(direct, ordinary, [], 1, 1, local)
        self.assertNotIn("developmentReplay", denied["context"]["lab"]["tools"])
        with self.assertRaises(ValueError):
            lead.accept(denied, proposal, [], local)

        stale = deepcopy(local)
        stale["baseline"]["diagnostics"][development_panel.DIAGNOSTIC]["panels"][0][
            "rows"
        ][0]["changed"] = 0
        stale_reading = lead.accept(packet, proposal, [], stale)["evidence"]
        self.assertEqual(
            (stale_reading["status"], stale_reading["checked"]), ("unavailable", 0)
        )
        swapped = deepcopy(local)
        swapped["baseline"]["graph"]["version"] = 2
        raw = _raw()
        raw["graph_digest"] = fingerprint(swapped["baseline"]["graph"])
        swapped["baseline"]["diagnostics"][development_panel.DIAGNOSTIC] = (
            development_panel.seal(raw)
        )
        swapped_reading = lead.accept(packet, proposal, [], swapped)["evidence"]
        self.assertEqual(
            (swapped_reading["status"], swapped_reading["checked"]), ("unavailable", 0)
        )
        refused = lead.research_request(direct, _CONFIG, [], 1, 1, swapped)
        self.assertFalse(
            refused["context"]["lab"]["tools"]["developmentReplay"]["available"]
        )

    def test_deep_replay_handoff_and_public_delivery_use_only_projected_evidence(self):
        direct, local = self._run_state()
        journal = _Journal(self.root)
        records = []
        proposals = (
            _hypothesis("Local detail is transferred one for one.", "-x"),
            _hypothesis(
                "Odd pixels receive an additional phase correction.", "-x + (x & 1)"
            ),
            _intervention("-x", "r1a1"),
            _intervention("-x + (x & 1)", "r1a2"),
        )
        for index, proposal in enumerate(proposals, 1):
            packet = lead.research_request(direct, _CONFIG, records, 1, index, local)
            record = lead._dispatch(
                packet,
                journal,
                _GROUP,
                SimpleNamespace(propose=lambda _: proposal),
                records,
                1,
                index,
                local,
            )
            self.assertIsNotNone(record)
            records.append(record)
        passed, challenged = [record["evidence"] for record in records[-2:]]
        self.assertEqual(passed["panel"], challenged["panel"])
        self.assertEqual(passed["splits"]["challenge"]["violating_rows"], 0)
        self.assertEqual(challenged["splits"]["challenge"]["violating_rows"], 4)
        self.assertIsNotNone(challenged["splits"]["challenge"]["witness"])
        packet = lead.research_request(direct, _CONFIG, records, 1, 5, local)
        self._assert_no_rows(packet)
        next_round = lead.research_request(direct, _CONFIG, records, 2, 1, local)
        self._assert_no_rows(next_round)
        self.assertEqual(next_round["context"]["lab"]["history"][3]["id"], "r1a4")
        review_config = _CONFIG | {"reviewer": "local", "maxActionsPerRound": 7}
        request_review = lead.research_request(
            direct, review_config, records, 1, 5, local
        )
        review = lead.accept(
            request_review,
            {
                "action": "review",
                "parents": ["r1a4"],
                "question": "Does the rival fit?",
            },
            records,
            local,
        )
        reviewer = lead.research_request(
            direct, review_config, [*records, review], 1, 6, local
        )
        self.assertEqual(reviewer["context"]["lab"]["role"], "reviewer")
        self.assertTrue(
            any(row["id"] == "r1a4" for row in reviewer["context"]["lab"]["history"])
        )
        self._assert_no_rows(reviewer)
        selection = {
            "winner": "r1a1",
            "rival": "r1a2",
            "support": "r1a3",
            "challenge": "r1a4",
        }
        self.assertEqual(
            packet["context"]["lab"]["depth"]["eligibleSelections"], [selection]
        )
        handoff = {
            "action": "handoff",
            "parents": ["r1a1", "r1a3"],
            "principle": "Preserve the signed local detail contribution.",
            "prediction": "The phase correction is inconsistent with replay.",
            "risk": "The sequence panel covers a local question.",
            "next_test": "Validate the implementation using the ordinary engineering gates.",
            "selection": {
                **selection,
                "reason": "Only the detail model passed the shared challenge.",
            },
            "contract": {
                "family": "temporal",
                "expect": [{"node": "coarse", "change": "body"}],
            },
        }
        record = lead._dispatch(
            packet,
            journal,
            _GROUP,
            SimpleNamespace(propose=lambda _: handoff),
            records,
            1,
            5,
            local,
        )
        self.assertIsNotNone(record)
        self.assertEqual(record["evidence"]["status"], "handed_off")
        public = lead.verify_records(self.root, journal.state)
        self._assert_no_rows(public)
        (report,) = public[_GROUP]
        self.assertEqual(report["stop"], "handoff")
        self.assertEqual(report["selected"], handoff["parents"])
        self.assertEqual(report["steps"][3]["depth"]["violations"], 4)
        private = lead.verify_records(self.root, journal.state, private=True)
        self.assertIsNotNone(
            private[_GROUP][0]["records"][3]["evidence"]["splits"]["challenge"][
                "witness"
            ]
        )
        from ispopt.workflow.research_notebook import markdown

        notebook = {"groups": {_GROUP: {"leadResearch": private[_GROUP]}}}
        self.assertNotIn("最大误差点", markdown(notebook))
        rendered = markdown(notebook, private=True)
        self.assertIn("最大误差点", rendered)
        self.assertIn("干预前 500，干预后", rendered)
        engineering = deepcopy(direct)
        self.assertTrue(
            lead.guide(
                engineering,
                _CONFIG,
                journal,
                _GROUP,
                lambda _: self.fail(
                    "a sealed lead round must not call a provider again"
                ),
            )
        )
        self.assertIn("localComparison", engineering["context"]["leadResearch"])
        self._assert_no_rows(engineering)

    def test_two_rounds_repair_a_measured_implementation_mismatch(self):
        frozen = {
            "version": 1,
            "output": "out",
            "nodes": [
                {"id": "coarse", "inputs": ["input"], "body": "return p[0]+1;"},
                {"id": "motion", "inputs": ["other"], "body": "return p[0];"},
                {
                    "id": "out",
                    "inputs": ["coarse", "motion"],
                    "body": "return p[0]+p[1];",
                },
            ],
        }
        wrong = deepcopy(frozen)
        wrong["nodes"][1]["body"] = "return p[0]+0;"
        repaired = deepcopy(wrong)
        repaired["nodes"][0]["body"] = "return 1+p[0];"
        baseline = _evaluation()
        raw = baseline["diagnostics"][development_panel.DIAGNOSTIC]
        raw = {key: value for key, value in raw.items() if key != "digest"}
        raw["graph_digest"] = fingerprint(frozen)
        baseline["diagnostics"][development_panel.DIAGNOSTIC] = development_panel.seal(
            raw
        )
        worker = _worker(baseline)
        worker.objective = {"graph": {"input_frames": ["input", "other"]}}
        worker.baseline = lambda: (deepcopy(frozen), deepcopy(baseline))
        costs = {fingerprint(wrong): 17, fingerprint(repaired): 12}
        worker.evaluate = lambda graph: {
            "passes": True,
            "exact": True,
            "error": {"mae": 0, "p99": 0, "max": 0},
            "cost": costs[fingerprint(graph)],
        }
        engine = DirectEngine(
            self.root / "groups" / _GROUP,
            runtime.CheckedAdapter(
                worker, {"mode": "sandbox"}, development_interventions=True
            ),
            lambda _: {"model_instructions": "Implement the chosen local experiment."},
        )
        engine.init(rounds=2, batch=1)
        journal = _Journal(self.root)
        card = journal.state["taskCard"]
        card["budget"]["rounds"] = 2
        ledger = read_json(engine.state_file)
        card["identity"] = {
            "baselineEvidenceHash": fingerprint(ledger["baseline"]),
            "objectiveHash": fingerprint(ledger["objective"]),
        }

        def selection(turn):
            return dict(
                zip(
                    ("winner", "rival", "support", "challenge"),
                    (f"r{turn}a{index}" for index in range(1, 5)),
                    strict=True,
                )
            )

        def handoff(turn, reduction, prototype=False):
            choice = selection(turn)
            contract = {
                "family": "temporal",
                "expect": [{"node": "coarse", "change": "body"}],
            }
            if prototype:
                contract["prototype"] = choice["support"]
            return {
                "action": "handoff",
                "parents": [choice["winner"], choice["support"]],
                "principle": "Preserve the coarse path arithmetic.",
                "prediction": "An implementation of the winning local expression lowers cost.",
                "risk": "An edit to the motion node leaves the coarse implementation unchanged.",
                "next_test": "Change the coarse node body and re-evaluate against the actual parent.",
                "selection": {
                    **choice,
                    "reason": "The winning prediction passed the shared check.",
                },
                "contract": contract,
                "forecast": {"metric": "total_delta", "at_most": reduction},
            }

        def guide(turn, proposals):
            transcript = []

            def propose(packet):
                transcript.append(packet)
                return proposals[len(transcript) - 1]

            request = engine.ask()
            self.assertEqual(request["context"]["round"], turn)
            self.assertTrue(
                lead.guide(
                    request,
                    _CONFIG,
                    journal,
                    _GROUP,
                    lambda role: SimpleNamespace(propose=propose),
                )
            )
            self.assertEqual(len(transcript), 5)
            for packet in transcript:
                context = packet["context"]
                replay_records = [
                    record
                    for record in context["lab"]["history"]
                    if record["proposal"]["action"] == "intervene"
                ]
                self._assert_no_rows(
                    {"baseline": context["baseline"], "replay_records": replay_records}
                )
            comparison = request["context"]["leadResearch"]["localComparison"]
            self.assertEqual(
                {key: record["id"] for key, record in comparison.items()},
                selection(turn),
            )
            journal.event(
                "provider_attempt",
                "search",
                group=_GROUP,
                round=turn,
                plan=request["plan"],
            )
            return transcript

        def score(turn, parent, graph):
            report = engine.tell(
                {
                    "candidates": [
                        {
                            "hypothesis": "Apply the local arithmetic mechanism.",
                            "parent": parent,
                            "graph": graph,
                        }
                    ]
                }
            )
            (candidate,) = report["attempts"]
            self.assertEqual(candidate["status"], "scored", candidate)
            ledger = read_json(engine.state_file)
            journal.event(
                "round_completed",
                "search",
                group=_GROUP,
                round=turn,
                evidenceHash=_round_evidence(ledger, turn),
            )
            return candidate["id"]

        guide(
            1,
            (
                _hypothesis("Local detail transfers linearly.", "-x"),
                _hypothesis(
                    "Odd points need a phase-dependent correction.", "-x+(x&1)"
                ),
                _intervention("-x", "r1a1"),
                _intervention("-x+(x&1)", "r1a2"),
                handoff(1, -2),
            ),
        )
        parent = score(1, "original", wrong)
        target = {
            "kind": "node",
            "node": "coarse",
            "bindings": {"x": "p[0]"},
            "variables": {"x": [0, 7]},
        }
        programs = [
            {"action": "program", "code": code, "tolerance": 0, "target": target}
            for code in ("result = 1 + x", "result = x")
        ]
        ideas = [
            _hypothesis("Preserve the unit offset in the coarse function.", "-x")
            | {"parents": ["r1a1", "r1a5"], "experiment": programs[0]},
            _hypothesis("The offset can be removed from the coarse function.", "0")
            | {"parents": ["r1a4", "r1a5"], "experiment": programs[1]},
        ]
        proposals = [
            program
            | {
                "parents": [f"r2a{index}"],
                "purpose": "Verify the coarse node directly.",
            }
            for index, program in enumerate(programs, 1)
        ]
        transcript = guide(2, (*ideas, *proposals, handoff(2, -3, prototype=True)))
        (feedback,) = transcript[0]["context"]["lab"]["engineering"]
        self.assertEqual(
            (
                feedback["candidate"],
                feedback["parent"],
                feedback["actual"],
                feedback["verdict"],
            ),
            (parent, "original", 1, "missed"),
        )
        self.assertEqual(
            feedback["attribution"]["diagnosis"], "implementation_mismatch"
        )
        self.assertEqual(
            feedback["attribution"]["checks"],
            [{"node": "coarse", "change": "body", "observed": False}],
        )
        candidate = score(2, parent, repaired)

        public = lead.verify_records(self.root, journal.state)[_GROUP]
        lead_evidence.validate_rounds(public, card["leadResearch"], complete=True)
        self._assert_no_rows(public)
        self.assertEqual([report["stop"] for report in public], ["handoff", "handoff"])
        self.assertEqual(public[1]["steps"][0]["parents"], ["r1a1", "r1a5"])
        self.assertEqual(public[1]["steps"][1]["parents"], ["r1a4", "r1a5"])
        self.assertNotEqual(
            public[0]["steps"][2]["depth"]["domain"],
            public[1]["steps"][2]["depth"]["domain"],
        )
        private = lead.study(self.root, journal.state, private=True)[_GROUP]
        self.assertEqual(private[0]["engineering"], [feedback])
        (final,) = private[1]["engineering"]
        self.assertEqual(
            (final["candidate"], final["parent"], final["actual"], final["verdict"]),
            (candidate, parent, -5, "met"),
        )
        self.assertEqual(final["attribution"]["verdict"], "consistent")
        self.assertEqual(final["attribution"]["prototype"], "matched")
        _, final_graph = read_json(engine.state_file)["attempts"]
        self.assertEqual(
            final_graph["graph_delta"]["changed_nodes"], {"coarse": ["body"]}
        )
        for turn, report in enumerate(private, 1):
            self.assertEqual(
                report["records"][-1]["proposal"]["selection"],
                handoff(turn, [-2, -3][turn - 1])["selection"],
            )
            for index in (2, 3):
                record = report["records"][index]
                proposal = record["proposal"]
                if turn == 1:
                    local = lead._local_data(self.root, _GROUP, _CONFIG)
                    reading = development_panel.run(
                        local, proposal["spec"], graph=frozen
                    )
                else:
                    reading = lab_experiment.run(frozen, {}, proposal, [])
                self.assertEqual(record["evidence"], reading)
                self.assertEqual(
                    public[turn - 1]["steps"][index]["depth"],
                    lead._reading(record, deep=True)["depth"],
                )


if __name__ == "__main__":
    unittest.main()
