"""Storage/computation contrasts use verified graphs and completed scores."""

from copy import deepcopy
import json
from pathlib import Path
import unittest

from ispopt.explore.engine import fingerprint
from ispopt.workflow.experiment import ResearchEngine
from ispopt.workflow.guidance import enrich_request
from ispopt.workflow.research import ResearchPlanner
from ispopt.workflow.factorial import schedule_study


def graph(compute=False, schedule=False):
    return {
        "version": 1,
        "output": "out",
        "nodes": [
            {
                "id": "filter",
                "body": "return p[0] + t; /* PRIVATE_BODY */",
                "inputs": [{"source": "current", "dx": 0}],
                "storage": "line" if schedule else "frame",
                "t": 1 if compute else 0,
                "bits": 10,
            },
            {"id": "out", "body": "return p[0];", "inputs": [{"source": "filter"}]},
            {"id": "unused", "body": "return p[0];", "inputs": [{"source": "current"}]},
        ],
    }


def row(ident, program, cost, *, parent="original", turn=1, passes=True):
    return {
        "id": ident,
        "round": turn,
        "parent": parent,
        "status": "baseline" if ident == "original" else "scored",
        "hash": fingerprint(program),
        "graph": program,
        "graph_delta": {"irrelevant": "PRIVATE_DELTA"},
        "evaluation": {"passes": passes, "cost": {"total": cost}},
    }


def context(*, controls=True):
    a0 = row("original", graph(), 100, turn=0)
    b1 = row("c002", graph(True, True), 65, turn=2)
    a1 = row("c001", graph(False, True), 85)
    b0 = row("c003", graph(True, False), 80, turn=2)
    returns = [b1, a1, b0] if controls else [b1]
    return {
        "round": 3,
        "baseline": a0,
        "parents": deepcopy(returns),
        "history": [
            {k: v for k, v in item.items() if k != "graph"} for item in returns
        ],
    }


class ScheduleStudyTest(unittest.TestCase):
    def test_full_factorial_and_redacted_result(self):
        request = context()
        original = deepcopy(request)
        result = schedule_study(request)
        self.assertEqual(original, request)
        self.assertEqual("complete", result["status"])
        self.assertEqual(
            {
                "compute_at_0": -20,
                "compute_at_1": -20,
                "schedule_at_A": -15,
                "schedule_at_B": -15,
                "interaction": 0,
            },
            result["contrasts"],
        )
        self.assertEqual([], result["missing_contrasts"])
        self.assertNotIn("next_control", result)
        result_json = json.dumps(result)
        self.assertNotIn("PRIVATE", result_json)
        self.assertNotIn(request["baseline"]["hash"], result_json)

    def test_nonzero_interaction_includes_both_fixed_factor_differences(self):
        request = context()
        request["history"][0]["evaluation"]["cost"]["total"] = 60
        contrasts = schedule_study(request)["contrasts"]
        self.assertEqual(-25, contrasts["compute_at_1"])
        self.assertEqual(-20, contrasts["schedule_at_B"])
        self.assertEqual(-5, contrasts["interaction"])

    def test_confounded_and_partial_suggest_the_visible_storage_source(self):
        request = context(controls=False)
        result = schedule_study(request)
        self.assertEqual("confounded", result["status"])
        self.assertEqual({}, result["contrasts"])
        self.assertEqual(
            {"cell": "B0", "parent_id": "c002", "schedule_from_id": "original"},
            result["next_control"],
        )
        request = context()
        request["parents"].pop(1)
        request["history"].pop(1)
        result = schedule_study(request)
        self.assertEqual("partial", result["status"])
        self.assertEqual(
            {"compute_at_0": -20, "schedule_at_B": -15}, result["contrasts"]
        )
        self.assertEqual(
            {"cell": "A1", "parent_id": "original", "schedule_from_id": "c002"},
            result["next_control"],
        )

    def test_hidden_and_ineligible_controls_avoid_duplicate_suggestions(self):
        request = context()
        request["parents"].pop()
        request["history"][1]["evaluation"]["passes"] = False
        result = schedule_study(request)
        self.assertEqual("outside_context", result["cells"]["B0"]["status"])
        self.assertEqual("ineligible", result["cells"]["A1"]["status"])
        self.assertEqual({}, result["contrasts"])
        self.assertNotIn("next_control", result)

    def test_working_graph_must_authenticate_against_same_id_history(self):
        request = context(controls=False)
        request["parents"][0]["graph"]["nodes"][0]["body"] = "return 23;"
        request["parents"][0]["hash"] = fingerprint(request["parents"][0]["graph"])
        self.assertIsNone(schedule_study(request))

    def test_assessment_requires_actual_completed_earlier_parent_and_passing_rows(self):
        for key, value in (
            ("parent", "c999"),
            ("parent", "c003"),
            ("round", 3),
            ("round", True),
            ("status", "reserved"),
            ("evaluation", {"cost": 40, "passes": False}),
            ("evaluation", {"cost": 110, "passes": True}),
        ):
            with self.subTest(key=key, value=value):
                request = context()
                request["history"][0][key] = value
                self.assertIsNone(schedule_study(request))
        request = context()
        request["baseline"]["evaluation"]["passes"] = False
        self.assertIsNone(schedule_study(request))

    def test_earlier_actual_parent_can_replace_original_in_the_comparison(self):
        request = context(controls=False)
        candidate_graph = request["parents"][0]["graph"]
        parent_graph = deepcopy(request["baseline"]["graph"])
        for item in (candidate_graph, parent_graph):
            item["nodes"][0]["bits"] = 8
        request["history"][0].update(parent="c001", hash=fingerprint(candidate_graph))
        parent = row("c001", parent_graph, 100)
        request["parents"].append(parent)
        request["history"].append({k: v for k, v in parent.items() if k != "graph"})
        result = schedule_study(request)
        self.assertEqual("c001", result["cells"]["A0"]["id"])
        self.assertEqual("c001", result["next_control"]["schedule_from_id"])

    def test_engine_guidance_assigns_one_visible_control_only_with_multiple_slots(self):
        original_graph = graph()
        parent_graph = graph()
        child_graph = graph(True, True)
        for program in (parent_graph, child_graph):
            program["nodes"][0]["bits"] = 8
        original = row("original", original_graph, 110, turn=0)
        parent = row("c001", parent_graph, 100)
        child = row("c002", child_graph, 65, turn=2, parent="c001")
        for measured in (original, parent, child):
            measured["category"] = "exact"
            measured["slot"] = 1
            measured["evaluation"].update(
                exact=True,
                cost=measured["evaluation"]["cost"]["total"],
                error={"mae": 0, "p99": 0, "max": 0},
            )
        engine = ResearchEngine(Path("."), None, planner=ResearchPlanner())
        for batch in (4, 1):
            with self.subTest(batch=batch):
                state = {
                    "task": "factorial-fixture",
                    "objective": {"selection": "cheapest"},
                    "baseline": original,
                    "attempts": [parent, child],
                    "rounds": [None, None],
                    "limits": {"rounds": 4, "batch": batch},
                }
                request = enrich_request(engine._request(state))
                self.assertEqual(
                    "confounded",
                    request["plan"]["research"]["schedule_study"]["status"],
                )
                questions = [
                    slot["experiment"]["research_question"]
                    for slot in request["plan"]["autonomy"]["slots"]
                ]
                controls = [
                    item for item in questions if item["kind"] == "isolate_schedule"
                ]
                self.assertEqual(batch, len(questions))
                self.assertEqual(int(batch > 1), len(controls))
                if not controls:
                    continue
                control = controls[0]
                self.assertEqual("c002", control["parent_id"])
                self.assertEqual("c001", control["schedule_from_id"])
                early = {
                    item["id"]
                    for item in request["context"]["parents"]
                    if item["round"] < request["context"]["round"]
                }
                self.assertTrue(
                    {control["parent_id"], control["schedule_from_id"]} <= early
                )

    def test_any_additional_graph_change_prevents_comparison(self):
        for change in (
            lambda g: g.update(output="filter"),
            lambda g: g.update(private_metadata="changed"),
            lambda g: g["nodes"].reverse(),
            lambda g: g["nodes"][0].update(bits=8),
            lambda g: g["nodes"][0].update(type="other"),
            lambda g: g["nodes"][0]["inputs"][0].update(dx=1),
            lambda g: g["nodes"][2].update(body="return 0;"),
            lambda g: g["nodes"][0].update(storage="automatic"),
            lambda g: g["nodes"][0].pop("storage"),
        ):
            with self.subTest(change=change):
                request = context(controls=False)
                candidate = request["parents"][0]["graph"]
                change(candidate)
                request["history"][0]["hash"] = fingerprint(candidate)
                self.assertIsNone(schedule_study(request))


if __name__ == "__main__":
    unittest.main()
