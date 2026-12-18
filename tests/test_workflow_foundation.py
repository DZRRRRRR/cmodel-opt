"""Verify the four research phases using independent, synthetic IP models."""

from copy import deepcopy
from hashlib import sha256
import unittest

from ispopt.workflow import foundation


def _graph(node, body):
    return {"version": 1, "output": node, "nodes": [{"id": node, "body": body}]}


_FILTER = _graph("filter", "return (3*p[0]+p[1]+2)/4;")
_ACCUMULATOR = _graph("accumulator", "return p[0]+p[1] > 31 ? 31 : p[0]+p[1];")


def _understand(node, purpose, role, evidence):
    return {
        "purpose": purpose,
        "mechanisms": [
            {
                "node": node,
                "role": role,
                "necessity": "The output changes at the integer decision boundary.",
                "evidence": evidence,
            }
        ],
        "unknowns": ["How frequently the boundary occurs in the enclosing workload."],
    }


def _model(node, reference, *, model_id="m1", bindings=None, domain=None):
    return {
        "id": model_id,
        "node": node,
        "law": "Map both inputs to an integer output under the stated quantization.",
        "bindings": {"x": "p[0]", "y": "p[1]"} if bindings is None else bindings,
        "domain": {"x": [0, 15], "y": [0, 15]} if domain is None else domain,
        "reference": reference,
        "invariants": ["The output is nondecreasing in either operand."],
    }


def _challenge(model_id="m1", challenge_id="q1"):
    return {
        "id": challenge_id,
        "model": model_id,
        "assumption": "The original precision is necessary at the decision boundary.",
        "rival": "A narrower state can make the same decision.",
        "distinguishing_input": "Try two inputs on opposite sides of a decision boundary.",
        "falsifier": "The hypothesized state merges two distinct required outputs.",
    }


def _idea(idea_id, principle, challenge_id="q1"):
    return {
        "id": idea_id,
        "challenge": challenge_id,
        "principle": principle,
        "assumption": "The observable response is preserved under this representation.",
        "eliminated_work": "Avoid a repeated decision on the same state.",
        "counterexample": "A state transition produces a different result at the boundary.",
    }


def _filter_understanding():
    return _understand(
        "filter",
        "Preserve the response of a two-tap smoothing filter.",
        "Blend two adjacent samples with unequal weights.",
        "Both ordered ports feed the weighted sum before dividing by four.",
    )


def _filter_steps():
    return (
        _filter_understanding(),
        {"models": [_model("filter", "(3*x+y+2)//4")]},
        {"challenges": [_challenge()]},
        {
            "ideas": [
                _idea("d1", "Retain the low-bit carry in a separate lane"),
                _idea("d2", "Replace the weighted sum with a differential update"),
            ]
        },
    )


def _accept(graph, responses):
    result = {}
    for phase, response in zip(foundation.PHASES, responses):
        result[phase] = foundation.accept(phase, response, graph, result)
    return result


class FoundationTests(unittest.TestCase):
    def test_filter_links_each_invention_to_its_source_checked_law(self):
        record = _accept(_FILTER, _filter_steps())
        result = record["model"]["source_checks"]["m1"]
        self.assertEqual(result["status"], "source_exhaustive")
        self.assertEqual(result["check"]["checked"], 256)
        self.assertEqual(result["check"]["max_error"], 0)
        for identifier in ("d1", "d2"):
            law = foundation.model_for(record, identifier)
            self.assertEqual(law["node"], "filter")
            self.assertEqual(law["reference"], "(3*x+y+2)//4")

    def test_non_image_saturating_state_retains_an_explicit_scope_limit(self):
        understand = _understand(
            "accumulator",
            "Accumulate electronic events with a fixed maximum.",
            "Clamp the next state when an increment crosses capacity.",
            "The state and increment are added before the cap is applied.",
        )
        model = _model(
            "accumulator",
            "min(31,x+y)",
            bindings={
                "x": "previous saturated counter state",
                "y": "current event increment",
            },
            domain={"x": [0, 31], "y": [0, 3]},
        )
        questions = {
            "challenges": [
                {
                    **_challenge(),
                    "distinguishing_input": "Compare increment one at states thirty and thirty-one.",
                    "falsifier": "Wrapping the counter produces zero for the latter input.",
                }
            ]
        }
        ideas = {
            "ideas": [
                _idea("d1", "Store remaining capacity instead of accumulated count"),
                _idea("d2", "Use a sticky terminal state once capacity is reached"),
            ]
        }
        record = _accept(
            _ACCUMULATOR, (understand, {"models": [model]}, questions, ideas)
        )
        self.assertEqual(
            record["model"]["source_checks"],
            {
                "m1": {"status": "declared_subproblem", "check": None},
            },
        )
        self.assertEqual(foundation.model_for(record, "d2"), model)

    def test_model_conflict_keeps_a_source_derived_counterexample(self):
        understand, model, challenges, _ = _filter_steps()
        model["models"][0]["reference"] = "(3*x+y+1)//4"
        record = _accept(_FILTER, (understand, model, challenges))
        source = record["model"]["source_checks"]["m1"]
        self.assertEqual(source["status"], "reference_mismatch")
        witness = source["check"]["witness"]
        x, y = witness["inputs"]["x"], witness["inputs"]["y"]
        self.assertEqual(witness["reference"], (3 * x + y + 2) // 4)
        self.assertEqual(witness["alternative"], (3 * x + y + 1) // 4)
        self.assertEqual(witness["error"], 1)
        self.assertEqual(record["challenge"]["challenges"][0]["model"], "m1")

    def test_stage_links_reject_unknown_and_duplicate_ids_or_an_uncovered_model(self):
        understand = _filter_understanding()
        no_real_node = deepcopy(understand)
        no_real_node["mechanisms"][0]["node"] = "ghost"
        with self.assertRaises(ValueError):
            foundation.accept("understand", no_real_node, _FILTER, {})
        prior = _accept(_FILTER, (understand,))
        first = _model("filter", "(3*x+y+2)//4")
        second = _model(
            "filter", "(3*x+y+2)//4", model_id="m2", domain={"x": [5, 9], "y": [0, 1]}
        )
        for models in (
            [{**first, "id": "m7"}],
            [first, first],
            [{**first, "node": "ghost"}],
        ):
            with self.subTest(models=models), self.assertRaises(ValueError):
                foundation.accept("model", {"models": models}, _FILTER, prior)
        prior["model"] = foundation.accept(
            "model", {"models": [first, second]}, _FILTER, prior
        )
        for questions in (
            [_challenge()],
            [_challenge(), _challenge("m2", "q1")],
            [_challenge(), _challenge("m3", "q2")],
            [_challenge(), _challenge("m2", "q9")],
        ):
            with self.subTest(questions=questions), self.assertRaises(ValueError):
                foundation.accept(
                    "challenge", {"challenges": questions}, _FILTER, prior
                )
        valid = {"challenges": [_challenge(), _challenge("m2", "q2")]}
        self.assertEqual(foundation.accept("challenge", valid, _FILTER, prior), valid)

    def test_invention_rejects_recycled_proposals_and_missing_challenge_links(self):
        prior = _accept(_FILTER, _filter_steps()[:3])
        first = _idea("d1", "Reuse state")
        for second in (
            _idea("d2", "ＲＥＵＳＥ　ＳＴＡＴＥ"),
            _idea("d2", "Reuse-state"),
            _idea("d2", "Replace a weighted sum", "q2"),
            _idea("d9", "Replace a weighted sum"),
            _idea("d1", "Replace a weighted sum"),
        ):
            with self.subTest(second=second), self.assertRaises(ValueError):
                foundation.accept("invent", {"ideas": [first, second]}, _FILTER, prior)

    def test_submitted_data_cannot_overwrite_source_evidence_or_prior_links(self):
        stages = _filter_steps()
        prior = _accept(_FILTER, stages[:1])
        forged = {**stages[1], "source_checks": {"m1": {"status": "source_exhaustive"}}}
        with self.assertRaises(ValueError):
            foundation.accept("model", forged, _FILTER, prior)
        single_point = deepcopy(stages[1])
        single_point["models"][0]["domain"] = {"x": [0, 0], "y": [0, 0]}
        with self.assertRaises(ValueError):
            foundation.accept("model", single_point, _FILTER, prior)

        record = _accept(_FILTER, stages)
        stages[1]["models"][0]["reference"] = "tampered"
        self.assertEqual(
            foundation.model_for(record, "d1")["reference"], "(3*x+y+2)//4"
        )
        record["challenge"]["challenges"][0]["model"] = "m6"
        with self.assertRaises(ValueError):
            foundation.model_for(record, "d1")
        record["invent"]["ideas"][0]["challenge"] = "q8"
        with self.assertRaises(ValueError):
            foundation.model_for(record, "d1")

    def test_policy_has_bounded_round_steps_and_commits_the_brief(self):
        description = "Preserve the legal transitions of the event counter."
        config = {"version": 1, "maxStepsPerRound": 6, "brief": description}
        self.assertEqual(
            foundation.policy_card(config),
            {
                "version": 1,
                "maxStepsPerRound": 6,
                "briefHash": sha256(description.encode()).hexdigest(),
            },
        )
        for changed in (
            {"maxStepsPerRound": 2},
            {"maxStepsPerRound": 13},
            {"maxStepsPerRound": 3.0},
            {"brief": None},
            {"brief": "  "},
            {"version": True},
        ):
            with self.subTest(changed=changed), self.assertRaises(ValueError):
                foundation.policy_card({**config, **changed})


if __name__ == "__main__":
    unittest.main()
