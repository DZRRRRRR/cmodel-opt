"""Check research replay using isolated synthetic, read-only ledger fixtures."""

from contextlib import redirect_stdout
from copy import deepcopy
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from ispopt.explore.engine import Engine, atomic_write
from ispopt.workflow import learning
from test_workflow_research import reading, row, trace_state


def fixture(run, *, strategy="research", complete=2, budget=2):
    group = "direct-01" if strategy == "direct" else "system-01"
    state = trace_state()
    parent = state["attempts"][1]
    restored = deepcopy(parent["graph"])
    restored["nodes"][-1]["t"] = 14
    restored["nodes"][-1]["body"] = (
        parent["graph"]["nodes"][-1]["body"] + " /* PRIVATE_SOURCE */"
    )
    parent["graph"]["nodes"][-1]["body"] += " /* PRIVATE_SOURCE */"
    child = row("c003", 2, "c002", parent["graph"], restored, reading(40), "exact")
    child["hypothesis"] = "PRIVATE_CHILD_HYPOTHESIS"
    future = {
        **child,
        "id": "c999",
        "round": 3,
        "hypothesis": "PRIVATE_FUTURE_HYPOTHESIS",
    }
    state["attempts"].extend((child, future))
    historical_plan = {
        "research": {"information_study": {"PRIVATE_RECORDED_TRACE": [[1, 2]]}},
        "instructions": "PRIVATE_RECORDED_INSTRUCTIONS",
        "autonomy": {
            "slots": [
                {
                    "parent_id": "original",
                    "mode": "anchor",
                    "experiment": {
                        "research_question": {"kind": "PRIVATE_RECORDED_QUESTION"}
                    },
                }
            ]
        },
    }
    state.update(
        version=1,
        rounds=[{"round": n, "plan": historical_plan} for n in range(1, complete + 1)],
        pending={"request": "PRIVATE_PENDING_REQUEST"},
    )
    state["limits"]["rounds"] = budget
    atomic_write(
        run / "experiment.json",
        {
            "version": 1,
            "groups": [
                {"id": group, "strategy": strategy},
                {"id": "system-02", "strategy": "research"},
            ],
        },
    )
    directory = run / "groups" / group
    directory.mkdir(parents=True)
    atomic_write(directory / "state.json", state)
    atomic_write(
        run / "autonomy.json",
        {
            "events": [
                {
                    "kind": "provider_attempt",
                    "group": group,
                    "round": 2,
                    "retry": 1,
                    "disposition": "dispatching",
                    "plan": historical_plan,
                },
                {
                    "kind": "provider_result",
                    "group": group,
                    "round": 2,
                    "retry": 1,
                    "disposition": "received",
                },
                {
                    "kind": "provider_attempt",
                    "group": "system-02",
                    "plan": {"private": "PRIVATE_OTHER_GROUP"},
                },
            ]
        },
    )
    (run / "audit.json").write_text("PRIVATE_INDEPENDENT_AUDIT")
    return group


class ResearchReplayTests(unittest.TestCase):
    def test_research_default_replans_only_earlier_rounds_and_reports_terminal_control(
        self,
    ):
        with TemporaryDirectory() as directory:
            run = Path(directory).resolve()
            group = fixture(run)
            calls = []
            actual_request = Engine._request

            def tracked(engine, state):
                calls.append([item["id"] for item in state["attempts"]])
                return actual_request(engine, state)

            with (
                patch.object(Engine, "_request", new=tracked),
                patch.object(learning, "read_json", wraps=learning.read_json) as read,
            ):
                report = learning.replay(run, group)
            self.assertEqual(
                {
                    call.args[0].relative_to(run).as_posix()
                    for call in read.call_args_list
                },
                {"experiment.json", "autonomy.json", f"groups/{group}/state.json"},
            )
            self.assertEqual(calls, [[], ["c001", "c002"]])

        self.assertEqual(
            (report["recorded_strategy"], report["replan_strategy"]),
            ("research", "research"),
        )
        first, second = report["rounds"]
        self.assertIsNone(first["replanned"]["research"]["controlled_test"])
        self.assertEqual(
            first["replanned"]["research"]["information_study"]["columns"],
            ["signal_a", "signal_b"],
        )
        self.assertEqual(
            first["replanned"]["research"]["source_math"]["items"][0]["node"], "stencil"
        )
        self.assertEqual(
            first["replanned"]["research"]["declared_stream_joins"][0]["node"],
            "estimator",
        )
        self.assertEqual(
            first["replanned"]["recommendation"]["slots"][1]["research_question"][
                "kind"
            ],
            "test_signal_subset",
        )
        self.assertEqual(
            second["replanned"]["research"]["controlled_test"]["parent_id"], "c002"
        )
        self.assertEqual(second["replanned"]["research"]["previous_controls"], [])
        (question,) = [
            slot["research_question"]
            for slot in second["replanned"]["recommendation"]["slots"]
            if slot["mode"] == "repair_quality"
        ]
        self.assertEqual(question["kind"], "parameter_binding_test")
        self.assertEqual(question["basis_id"], "c002")
        self.assertNotIn(
            "research_question",
            second["historical"]["provider_recommendation"]["slots"][0],
        )
        self.assertNotIn(
            "research_question",
            second["historical"]["engine_recommendation"]["slots"][0],
        )
        terminal = report["retrospective"]
        self.assertEqual(
            terminal["scope"], "completed_development_without_new_recommendation"
        )
        self.assertTrue(terminal["budget_exhausted"])
        self.assertEqual(terminal["through_round"], 2)
        (check,) = terminal["controls"]
        self.assertEqual((check["parent_id"], check["child_id"]), ("c002", "c003"))
        self.assertEqual(check["control"], "binding_only")
        self.assertEqual(check["verdict"], "responses_restored_on_development")

        encoded = json.dumps(report)
        rendered = learning.markdown(report)
        for payload in (encoded, rendered):
            for private in (
                "PRIVATE_",
                "410253",
                "-33562",
                "c999",
                "information_trace",
            ):
                self.assertNotIn(private, payload)
        self.assertIn("Retrospective controls through round 2", rendered)
        self.assertIn("Exact sample conflict", rendered)
        self.assertIn("minimum possible worst-case error 3 exceeds 0", rendered)
        self.assertIn("restore 0 → 14", rendered)

    def test_released_strategy_allows_only_explicit_offline_counterfactual(self):
        with TemporaryDirectory() as directory:
            run = Path(directory).resolve()
            group = fixture(run, strategy="released")
            before = {p.relative_to(run): p.read_bytes() for p in run.rglob("*.json")}
            normal = learning.replay(run, group)
            with redirect_stdout(StringIO()) as output:
                self.assertEqual(
                    learning.main(
                        [
                            str(run),
                            "--group",
                            group,
                            "--strategy",
                            "research",
                            "--format",
                            "json",
                        ]
                    ),
                    0,
                )
            counterfactual = json.loads(output.getvalue())
            after = {p.relative_to(run): p.read_bytes() for p in run.rglob("*.json")}
            self.assertEqual(before, after)
        self.assertEqual(normal["replan_strategy"], "released")
        self.assertNotIn("research", normal["rounds"][1]["replanned"])
        self.assertNotIn("retrospective", normal)
        self.assertEqual(counterfactual["recorded_strategy"], "released")
        self.assertEqual(counterfactual["strategy"], "released")
        self.assertEqual(counterfactual["replan_strategy"], "research")
        self.assertEqual(
            counterfactual["rounds"][1]["replanned"]["research"]["controlled_test"][
                "parent_id"
            ],
            "c002",
        )
        self.assertIn(
            "Recorded strategy — `released`", learning.markdown(counterfactual)
        )
        self.assertIn(
            "Replanned strategy — `research`", learning.markdown(counterfactual)
        )

    def test_direct_group_cannot_be_replanned_as_research(self):
        with TemporaryDirectory() as directory:
            run = Path(directory).resolve()
            group = fixture(run, strategy="direct")
            with self.assertRaisesRegex(ValueError, "direct group cannot"):
                learning.replay(run, group, strategy="research")
            report = learning.replay(run, group)
        self.assertEqual(report["replan_strategy"], "direct")
        self.assertNotIn("research", report["rounds"][1]["replanned"])
        self.assertNotIn("information_study", str(report))

    def test_uncompleted_attempt_cannot_affect_research_or_retrospective(self):
        with TemporaryDirectory() as directory:
            run = Path(directory).resolve()
            group = fixture(run, complete=1)
            report = learning.replay(run, group)
        pending = report["rounds"][-1]
        self.assertEqual(pending["state"], "unobserved")
        self.assertEqual(pending["observed"], [])
        self.assertEqual(pending["replanned"]["research"]["previous_controls"], [])
        self.assertNotIn("retrospective", report)
        self.assertNotIn("c003", str(pending))


if __name__ == "__main__":
    unittest.main()
