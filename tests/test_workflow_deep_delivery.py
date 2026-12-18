"""Close a representation repair loop through the managed CLI on a fixed point oracle."""

from copy import deepcopy
from hashlib import sha256
import json
import unittest

from test_workflow_prestudy_delivery import BRIEF, PrestudyDeliveryFixture
from test_workflow_research_delivery import TRACE_SECRETS


DEEP_POLICY = {"version": 1, "maxStepsPerRound": 6, "brief": BRIEF}
UNDERSTANDING = {
    "purpose": "DEEP_FIXTURE_PURPOSE preserve the response to each point input",
    "mechanisms": [
        {
            "node": "point",
            "role": "DEEP_FIXTURE_ROLE forward the input to the output",
            "necessity": "DEEP_FIXTURE_NECESSITY each value is independently observable",
            "evidence": "DEEP_FIXTURE_SOURCE the only observed point operation reads and returns a value",
        }
    ],
    "unknowns": [
        "DEEP_FIXTURE_SCOPE no measured output cost is identified by this interpretation"
    ],
}
MODEL = {
    "models": [
        {
            "id": "m1",
            "node": "point",
            "law": "DEEP_FIXTURE_LAW the point response equals its input",
            "bindings": {"x": "p[0]"},
            "domain": {"x": [0, 3]},
            "reference": "x",
            "invariants": [
                "DEEP_FIXTURE_INVARIANT distinct inputs give distinct outputs"
            ],
        }
    ],
}
CHALLENGE = {
    "challenges": [
        {
            "id": "q1",
            "model": "m1",
            "assumption": "DEEP_FIXTURE_SCOPE a lower precision response remains acceptable",
            "rival": "DEEP_FIXTURE_RIVAL full output precision is observable",
            "distinguishing_input": "DEEP_FIXTURE_INPUT use a pair that has equal parity and different magnitude",
            "falsifier": "DEEP_FIXTURE_FALSIFIER a pair with different outputs refutes replacement by parity",
        }
    ],
}
PROPOSAL = {
    "action": "test",
    "id": "d1",
    "node": "point",
    "bindings": {"x": "p[0]"},
    "principle": "DEEP_FIXTURE_PARITY preserve only the low bit",
    "assumption": "DEEP_FIXTURE_DOMAIN values are unsigned within the declared range",
    "eliminated_work": "DEEP_FIXTURE_DROP discard upper bits before representing the output",
    "counterexample": "DEEP_FIXTURE_PAIR two values may have the same low bit",
    "rival": "DEEP_FIXTURE_FULL keep the original full value",
    "prediction": "DEEP_FIXTURE_PREDICTION one bit may retain enough information",
    "signals": ["x%2"],
    "claim": {
        "variables": {"x": [0, 3]},
        "reference": "x",
        "alternative": "x%2",
        "tolerance": 0,
    },
}
REPAIR = {
    **deepcopy(PROPOSAL),
    "principle": "DEEP_FIXTURE_REPAIR split the value into its low bit and quotient",
    "signals": ["x%2", "x//2"],
    "claim": {**PROPOSAL["claim"], "alternative": "(x//2)*2+x%2"},
}
SECOND_ROUTE = {
    **deepcopy(PROPOSAL),
    "id": "d2",
    "principle": "DEEP_FIXTURE_CONSTANT represent every value with the same signal",
    "assumption": "DEEP_FIXTURE_CONSTANT_SCOPE the magnitude can be omitted",
    "eliminated_work": "DEEP_FIXTURE_CONSTANT_READ avoid reading the input for the representation",
    "counterexample": "DEEP_FIXTURE_CONSTANT_PAIR two unequal values have different outputs",
    "rival": "DEEP_FIXTURE_CONSTANT_RIVAL keep the original full value",
    "prediction": "DEEP_FIXTURE_CONSTANT_PREDICTION a fixed signal might suffice",
    "signals": ["0"],
    "claim": {**PROPOSAL["claim"], "alternative": "0"},
}
CONCLUSION = {
    "action": "conclude",
    "selected": ["d1"],
    "reason": "DEEP_FIXTURE_REASON the repaired representation distinguishes the tested points",
    "next_test": "DEEP_FIXTURE_NEXT test the measured cost in the ordinary candidate round",
}


def inventions(*proposals):
    fields = ("id", "principle", "assumption", "eliminated_work", "counterexample")
    return {
        "ideas": [
            {"challenge": "q1", **{key: proposal[key] for key in fields}}
            for proposal in proposals
        ],
    }


class DeepDeliveryTests(PrestudyDeliveryFixture, unittest.TestCase):
    def prepare_repair_study(self):
        self.config["deepResearch"] = DEEP_POLICY
        self.set_response("understand", UNDERSTANDING)
        self.set_response("model", MODEL)
        self.set_response("challenge", CHALLENGE)
        self.set_response("invent", inventions(PROPOSAL, SECOND_ROUTE))
        self.set_response("investigate-1", PROPOSAL)
        self.set_response("investigate-2", REPAIR)
        self.set_response("investigate-3", SECOND_ROUTE)
        self.set_response("investigate-4", CONCLUSION)
        return self.prepare(prestudy=False)

    def test_counterexample_drives_repair_and_survives_candidate_interruption(self):
        task = self.prepare_repair_study()
        self.assertEqual(
            task["deepResearch"],
            {
                "version": 1,
                "maxStepsPerRound": 6,
                "briefHash": sha256(BRIEF.encode()).hexdigest(),
            },
        )
        self.assertNotIn("prestudy", task)
        (self.root / "interrupt-candidate").touch()

        interrupted = self.cli("auto", self.run_dir, returncode=2)
        self.assertEqual(interrupted["reason"], "interrupted")
        checkpoint = self.requests()
        self.assertEqual(
            [request.get("phase") for request in checkpoint],
            ["understand", "model", "challenge", "invent", *("investigate",) * 4, None],
        )
        first, second, third, fourth = checkpoint[4:8]
        self.assertEqual(first["context"]["investigation"]["steps"], [])
        failed = second["context"]["investigation"]["steps"][-1]
        self.assertEqual(failed["proposal"], PROPOSAL)
        self.assertEqual(failed["evidence"]["source"]["status"], "source_exhaustive")
        self.assertEqual(failed["evidence"]["status"], "information_loss")
        representation = failed["evidence"]["representation"]
        self.assertEqual(representation["minimum_worst_error"], 1)
        witness = representation["witness"]
        left = witness["left"]["inputs"]["x"]
        right = witness["right"]["inputs"]["x"]
        self.assertEqual(left % 2, right % 2)
        self.assertEqual(abs(left - right), 2)
        self.assertEqual(witness["left"]["reference"], left)
        self.assertEqual(witness["right"]["reference"], right)
        self.assertEqual(witness["signals"], [left % 2])
        self.assertIn({"variable": "x", "low_bits": 2}, representation["repairs"])

        repaired = third["context"]["investigation"]["steps"][-1]
        self.assertEqual(repaired["proposal"], REPAIR)
        self.assertEqual(repaired["evidence"]["source"]["status"], "source_exhaustive")
        self.assertEqual(repaired["evidence"]["status"], "supported")
        self.assertIsNone(repaired["evidence"]["representation"]["witness"])
        self.assertEqual(
            repaired["evidence"]["representation"]["minimum_worst_error"], 0
        )
        self.assertEqual(repaired["evidence"]["arithmetic"]["checked"], 4)
        self.assertEqual(repaired["evidence"]["arithmetic"]["max_error"], 0)
        rival = fourth["context"]["investigation"]["steps"][-1]
        self.assertEqual(rival["proposal"], SECOND_ROUTE)
        self.assertEqual(rival["evidence"]["status"], "information_loss")
        self.assertEqual(rival["evidence"]["representation"]["minimum_worst_error"], 2)

        result = self.cli("auto", self.run_dir)
        self.verify(result)
        requests = self.requests()
        self.assertEqual(requests[:-1], checkpoint)
        for candidate in (checkpoint[-1], requests[-1]):
            self.assertNotIn("phase", candidate)
            self.assertEqual(candidate["slots"], 2)
            research = candidate["context"]["investigation"]
            self.assertEqual(research["selected"], ["d1"])
            (finding,) = research["findings"]
            self.assertEqual(finding["proposal"], REPAIR)
            self.assertEqual(finding["evidence"]["status"], "supported")
        for request in requests:
            for secret in (*TRACE_SECRETS, "PRIVATE_SYNTHETIC_AUDIT", str(self.root)):
                self.assertNotIn(secret, json.dumps(request))

        public = self.cli("study", self.run_dir)["groups"]["single-01"]
        self.assertEqual(set(public), {"investigation"})
        (round_report,) = public["investigation"]
        self.assertEqual(round_report["round"], 1)
        self.assertEqual(round_report["stop"], "concluded")
        self.assertEqual(round_report["selected"], ["d1"])
        self.assertEqual(
            [step["status"] for step in round_report["steps"]],
            [
                "understood",
                "modeled",
                "challenged",
                "invented",
                "information_loss",
                "supported",
                "information_loss",
                "concluded",
            ],
        )
        self.assertEqual(round_report["steps"][4]["minimumWorstError"], "1")
        self.assertEqual(round_report["steps"][4]["repairBits"], 2)
        self.assertEqual(round_report["steps"][5]["minimumWorstError"], "0")
        public_json = json.dumps(public)
        for secret in ("DEEP_FIXTURE_", '"witness"', '"bindings"'):
            self.assertNotIn(secret, public_json)
        private = self.cli("study", self.run_dir, "--private")["groups"]["single-01"]
        (private_round,) = private["investigation"]
        self.assertIn(REPAIR["principle"], json.dumps(private_round["records"]))

        nodes = json.loads((self.delivery / "nodes.json").read_text())
        studio = json.loads((self.delivery / "studio.json").read_text())["cases"][0]
        self.assertEqual(nodes["trace"]["investigation"]["single-01"], [round_report])
        self.assertEqual(
            studio["autonomy"]["investigation"]["single-01"], [round_report]
        )

        for artifact in (self.run_dir / "autonomy.json", *self.delivery.iterdir()):
            self.assertNotIn(b"DEEP_FIXTURE_", artifact.read_bytes(), artifact.name)
        self.assertEqual(self.cli("auto", self.run_dir), result)
        self.assertEqual(self.requests(), requests)

        private_record = self.run_dir / "groups/single-01/investigation-01-05.json"
        private_record.write_text('{"tampered": true}')
        self.assertIn("error", self.cli("study", self.run_dir, returncode=2))
        blocked = self.cli("auto", self.run_dir, returncode=2)
        self.assertEqual(blocked["reason"], "investigation_changed")
        self.assertEqual(self.requests(), requests)
        self.verify(result)

    def test_interrupted_repair_call_is_not_repeated(self):
        self.prepare_repair_study()
        (self.root / "interrupt-investigate-2").touch()
        interrupted = self.cli("auto", self.run_dir, returncode=2)
        self.assertEqual(interrupted["reason"], "interrupted")
        checkpoint = self.requests()
        self.assertEqual(
            [request["phase"] for request in checkpoint],
            [
                "understand",
                "model",
                "challenge",
                "invent",
                "investigate",
                "investigate",
            ],
        )

        for _ in range(2):
            blocked = self.cli("auto", self.run_dir, returncode=2)
            self.assertEqual(blocked["reason"], "research_inconclusive")
        self.assertEqual(self.requests(), checkpoint)
        self.assertFalse(self.delivery.exists())
        public = self.cli("study", self.run_dir)["groups"]["single-01"]
        (report,) = public["investigation"]
        self.assertEqual(report["stop"], "fallback")
        self.assertEqual(report["steps"][-2]["status"], "information_loss")
        self.assertEqual(report["steps"][-1]["status"], "interrupted")

    def test_formal_abstention_does_not_dispatch_candidate_generation(self):
        self.prepare_repair_study()
        self.set_response("investigate-4", {**CONCLUSION, "selected": []})
        blocked = self.cli("auto", self.run_dir, returncode=2)
        self.assertEqual(blocked["reason"], "research_inconclusive")
        requests = self.requests()
        self.assertEqual(len(requests), 8)
        self.assertTrue(all("phase" in request for request in requests))
        self.assertFalse(self.delivery.exists())
        public = self.cli("study", self.run_dir)["groups"]["single-01"]
        (report,) = public["investigation"]
        self.assertEqual(report["stop"], "concluded")
        self.assertEqual(report["selected"], [])
        self.assertEqual(self.cli("auto", self.run_dir, returncode=2), blocked)
        self.assertEqual(self.requests(), requests)

    def test_fifo_occupancy_distinguishes_the_two_valid_prior_counts(self):
        for path in (self.project / "adapter.py", self.root / "provider.py"):
            source = path.read_text()
            for original, fifo in (
                ('"point"', '"occupancy"'),
                ("return p[0];", "return p[0] + p[1] - p[2];"),
                ("return p[0] + 0;", "return p[0] + (p[1] - p[2]);"),
                ("return p[0] / 2;", "return p[0] + p[1];"),
            ):
                source = source.replace(original, fifo)
            path.write_text(source)
        brief = (
            "A FIFO count holds when enqueue and dequeue agree. Enqueue alone increases "
            "the count by one and dequeue alone decreases it by one."
        )
        self.config["deepResearch"] = {**DEEP_POLICY, "brief": brief}
        self.set_response(
            "understand",
            {
                "purpose": "Update FIFO occupancy after valid enqueue and dequeue decisions.",
                "mechanisms": [
                    {
                        "node": "occupancy",
                        "role": "count update",
                        "necessity": "backpressure uses occupancy",
                        "evidence": "the expression adds the accepted enqueue and subtracts the accepted dequeue",
                    }
                ],
                "unknowns": [
                    "Status generation for empty and full cases is outside this test."
                ],
            },
        )
        model = {
            "id": "m1",
            "node": "occupancy",
            "law": "Previous count plus the signed net change from accepted requests.",
            "bindings": {"x": "p[0]", "y": "p[1]", "z": "p[2]"},
            "domain": {"x": [1, 2], "y": [0, 1], "z": [0, 1]},
            "reference": "x+y-z",
            "invariants": ["Equal accepted inputs leave the count unchanged."],
        }
        self.set_response("model", {"models": [model]})
        self.set_response(
            "challenge",
            {
                "challenges": [
                    {
                        "id": "q1",
                        "model": "m1",
                        "assumption": "Net enqueue minus dequeue is sufficient.",
                        "rival": "Prior count matters even while no transfer occurs.",
                        "distinguishing_input": "Keep both requests idle at two different valid counts.",
                        "falsifier": "If outputs differ for identical net change, that change alone is insufficient.",
                    }
                ]
            },
        )
        claim = {
            "variables": model["domain"],
            "reference": model["reference"],
            "tolerance": 0,
        }
        proposal = {
            "action": "test",
            "id": "d1",
            "node": "occupancy",
            "bindings": model["bindings"],
            "principle": "Encode only the signed net request count.",
            "assumption": "The previous count can be fixed at one.",
            "eliminated_work": "Avoid reading the count register.",
            "counterexample": "No accepted requests at two different valid prior counts.",
            "rival": "Read both prior count and net request count.",
            "prediction": "Net change is sufficient throughout the given count range.",
            "signals": ["y-z"],
            "claim": {**claim, "alternative": "1+y-z"},
        }
        repair = {
            **proposal,
            "principle": "Encode the previous count and signed net request count separately.",
            "signals": ["x", "y-z"],
            "claim": {**claim, "alternative": "x+(y-z)"},
        }
        rival = {
            **proposal,
            "id": "d2",
            "principle": "Retain the previous count alone.",
            "assumption": "Accepted requests always cancel.",
            "eliminated_work": "Omit the accepted request count.",
            "counterexample": "Accept enqueue alone and observe the count increase.",
            "signals": ["x"],
            "claim": {**claim, "alternative": "x"},
        }
        self.set_response("invent", inventions(proposal, rival))
        self.set_response("investigate-1", proposal)
        self.set_response("investigate-2", repair)
        self.set_response("investigate-3", rival)
        self.set_response("investigate-4", CONCLUSION)
        self.prepare(prestudy=False)

        self.verify(self.cli("auto", self.run_dir))
        after_test = self.requests()[5]["context"]["investigation"]["steps"][-1]
        evidence = after_test["evidence"]
        self.assertEqual(evidence["status"], "information_loss")
        self.assertEqual(evidence["source"]["status"], "source_exhaustive")
        witness = evidence["representation"]["witness"]
        left, right = witness["left"], witness["right"]
        self.assertEqual(
            left["inputs"]["y"] - left["inputs"]["z"], witness["signals"][0]
        )
        self.assertEqual(
            right["inputs"]["y"] - right["inputs"]["z"], witness["signals"][0]
        )
        self.assertEqual(left["reference"] + 1, right["reference"])
        (chosen,) = self.requests()[-1]["context"]["investigation"]["findings"]
        self.assertEqual(chosen["evidence"]["representation"]["checked"], 8)
        self.assertEqual(chosen["evidence"]["representation"]["minimum_worst_error"], 0)


if __name__ == "__main__":
    unittest.main()
