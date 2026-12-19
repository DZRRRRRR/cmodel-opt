"""Exercise library evidence with synthetic local programs and old observations."""

from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from ispopt.workflow import lab_experiment, research_memory as memory
from ispopt.workflow.lead_evidence import eligible

TARGET = {
    "kind": "node",
    "node": "point",
    "variables": {"x": [0, 3]},
    "bindings": {"x": "p[0]"},
}
GRAPH = {
    "version": 1,
    "output": "point",
    "nodes": [{"id": "point", "inputs": ["input"], "body": "return p[0];"}],
}


def record(identifier, action, status, parents=(), **fields):
    return {
        "id": identifier,
        "proposal": {"action": action, "parents": list(parents), **fields},
        "evidence": {"status": status},
    }


def program(identifier, code):
    row = record(
        identifier, "program", "supported", code=code, target=TARGET, tolerance=0
    )
    row["evidence"].update(checked=4, max_error=0, violating_rows=0, witness=None)
    return row


def history(records, readings=()):
    return [
        (
            "a" * 64,
            "system-01",
            [{"round": 1, "records": records, "engineering": readings}],
        )
    ]


class ResearchMemoryTests(unittest.TestCase):
    def test_review_does_not_erase_measurement_but_is_preserved_in_lower_priority_prior(
        self,
    ):
        code = "result = x"
        rows = [
            program("r1a1", code),
            record("r1a2", "review", "review_requested", ["r1a1"]),
            record("r1a3", "critique", "challenged", ["r1a2"], reason="PRIVATE_REVIEW"),
            program("r1a4", "result = x + 0"),
        ]
        live = {row["id"]: {**row["proposal"], **row["evidence"]} for row in rows}
        self.assertEqual(eligible(live), {"r1a4"})
        library, _ = memory.collect(history(rows))
        prior = memory.catalog(library, GRAPH)
        fresh, challenged = prior["entries"]
        self.assertFalse(fresh["observations"][0]["review_challenged"])
        self.assertEqual(challenged["code"], code)
        observation = challenged["observations"][0]
        self.assertEqual(observation["status"], "supported")
        self.assertTrue(observation["review_challenged"])
        self.assertNotIn("PRIVATE_REVIEW", json.dumps(prior))
        self.assertEqual(prior["scope"], "prior_only_requires_fresh_local_transfer")
        altered = deepcopy(GRAPH)
        altered["nodes"][0]["body"] = "return p[0]+1;"
        outcome = memory.transfer(
            altered, library, {"entry": challenged["id"], "target": TARGET}
        )
        self.assertEqual((outcome["status"], outcome["checked"]), ("counterexample", 4))

    def test_handoff_diagnosis_is_not_prototype_credit_for_all_selected_programs(self):
        ids = ["r1a1", "r1a2", "r1a3"]
        rows = [
            program(ids[0], "result = x"),
            program(ids[1], "result = x + 0"),
            record(ids[2], "hypothesis", "recorded"),
            record(
                "r1a4", "handoff", "handed_off", ids, contract={"prototype": ids[0]}
            ),
        ]
        readings = [
            {
                "selected": ids,
                "handoff": "r1a4",
                "attribution": {"diagnosis": "paired_gain", "prototype": "matched"},
            },
            {
                "selected": ids,
                "handoff": "r1a4",
                "attribution": {
                    "diagnosis": "implementation_mismatch",
                    "controls_for": ["c001"],
                },
            },
        ]
        library, _ = memory.collect(history(rows, readings))
        observations = {
            row["observations"][0]["step"]: row["observations"][0]
            for row in library["entries"]
        }
        for outcome in observations.values():
            self.assertEqual(outcome["diagnoses"], ["paired_gain"])
            self.assertEqual(outcome["diagnosis_scope"], "handoff")
        self.assertEqual(observations[ids[0]]["prototype_checks"], ["matched"])
        self.assertEqual(observations[ids[1]]["prototype_checks"], [])

    def test_measured_revision_links_the_challenged_parent_in_the_library(self):
        before = program("r1a1", "result = x + (x == 2)")
        before["evidence"] = lab_experiment.run(GRAPH, {}, before["proposal"], [])
        review = record("r1a2", "review", "review_requested", ["r1a1"])
        critique = record("r1a3", "critique", "challenged", ["r1a2"])
        after = program("r1a4", "result = x")
        after["proposal"]["parents"] = [before["id"], critique["id"]]
        after["evidence"] = lab_experiment.run(GRAPH, {}, after["proposal"], [before])
        library, _ = memory.collect(history([before, review, critique, after]))
        observations = {
            row["observations"][0]["step"]: row["observations"][0]
            for row in library["entries"]
        }
        self.assertTrue(observations[before["id"]]["review_challenged"])
        revision = observations[after["id"]]["revision"]
        self.assertEqual(
            revision,
            {
                "parent": before["id"],
                "status": "paired",
                "fixed": 1,
                "regressed": 0,
                "still_failing": 0,
                "both_pass": 3,
            },
        )
        for entry in library["entries"]:
            memory._check_entry(entry)
        current = memory.catalog(library, GRAPH)["entries"][0]["observations"][0]
        self.assertEqual(
            current["revision"], {k: v for k, v in revision.items() if k != "parent"}
        )

    def test_legacy_validation_catalog_scope_and_same_observation_upgrade(self):
        rows = [program("r1a1", "result = x")]
        library, _ = memory.collect(history(rows))
        legacy = deepcopy(library)
        original = legacy["entries"][0]["observations"][0]
        for field in ("diagnosis_scope", "prototype_checks", "review_challenged"):
            original.pop(field)
        original["diagnoses"] = ["paired_gain"]
        with TemporaryDirectory() as scratch:
            path = Path(scratch) / "legacy.json"
            raw = json.dumps(legacy).encode()
            path.write_bytes(raw)
            loaded = memory.load(
                Path(scratch).resolve(),
                {"path": path.name, "sha256": sha256(raw).hexdigest()},
            )
        prior = memory.catalog(loaded, GRAPH)["entries"][0]["observations"][0]
        self.assertEqual(prior["diagnosis_scope"], "legacy_unlinked")
        self.assertIsNone(prior["review_challenged"])
        self.assertEqual(prior["prototype_checks"], [])
        self.assertEqual(prior["diagnoses"], ["paired_gain"])
        rebuilt, _ = memory.collect(history(rows), loaded)
        self.assertEqual(rebuilt, library)
        self.assertEqual(loaded, legacy)
        for entry in rebuilt["entries"]:
            memory._check_entry(entry)
        invalid = deepcopy(library["entries"][0])
        invalid["observations"][0]["prototype_checks"] = ["private prose"]
        with self.assertRaises(ValueError):
            memory._check_entry(invalid)


if __name__ == "__main__":
    unittest.main()
