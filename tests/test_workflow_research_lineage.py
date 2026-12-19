"""Lineage is pinned separately from entry ranking and never sourced from holdout."""

from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from ispopt.workflow import (
    evolution,
    lead,
    lead_evidence,
    promotion,
    research_lineage as lineage,
    research_memory,
)
from ispopt.workflow.project import lead_strategy_hash

import test_workflow_promotion as fixtures


def digest(value):
    return sha256(value.encode()).hexdigest()


def development(name):
    return {
        "qualification": {
            "originalFamilyHash": digest(name),
            "dataSplit": "development-module",
        },
        "leadResearch": {"version": 2},
        "identity": {
            "sources": {"original": digest(name + ".c")},
            "baselineHash": digest(name + "-normalized"),
        },
    }


def record(name):
    return (
        digest("delivery-" + name),
        "system-01",
        [{"round": 1, "records": [], "engineering": [{"verdict": "missed"}]}],
        lineage.development(development(name)),
    )


class LineageTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.owner = SimpleNamespace(
            directory=self.root,
            config={
                "mode": "comparison",
                "leadResearch": {
                    "version": 2,
                    "lead": "openai-compatible",
                    "maxActionsPerRound": 8,
                    "brief": "Compare competing explanations.",
                },
            },
        )

    def derive(self, name, histories):
        output = self.root / name
        with (
            patch.object(evolution.Project, "load", return_value=self.owner),
            patch.object(evolution, "_histories", return_value=histories),
        ):
            report = evolution.propose("owner.json", output, [])
        ref = json.loads(output.read_text())["leadResearch"]["library"]
        self.assertEqual(report["libraryFile"], ref["path"])
        return ref

    def test_replay_only_lineage_is_inherited_even_without_catalog_entries(self):
        first = self.derive("one.json", [record("iris")])
        self.assertEqual(research_memory.load(self.root, first)["entries"], [])
        self.owner.config["leadResearch"]["library"] = first
        second = self.derive("two.json", [record("lens")])
        expected = lineage.merge([record("iris")[3], record("lens")[3]])
        self.assertEqual(second["lineage"], expected)
        self.assertTrue(expected["complete"])
        self.assertEqual(len(expected["families"]), 2)
        self.assertEqual(len(expected["baselines"]), 2)
        # The learning run itself had an ancestor. Keep it even on a new owner.
        source = development("lens")
        source["leadResearch"].update(
            libraryHash=first["sha256"], libraryLineage=first["lineage"]
        )
        self.assertEqual(lineage.development(source), expected)
        source["qualification"]["dataSplit"] = "unseen-module"
        with self.assertRaisesRegex(ValueError, "reserved for evaluation"):
            lineage.development(source)

    def test_unknown_lineage_and_legacy_library_never_become_clean(self):
        card = development("iris")
        del card["qualification"]
        unknown = lineage.development(card)
        self.assertFalse(unknown["complete"])
        self.assertFalse(lineage.merge([unknown, record("lens")[3]])["complete"])
        path = self.root / "old.json"
        path.write_text('{"version":1,"entries":[]}')
        ref = {"path": path.name, "sha256": sha256(path.read_bytes()).hexdigest()}
        self.assertEqual(research_memory.load(self.root, ref)["version"], 1)
        self.owner.config["leadResearch"]["library"] = ref
        old = self.derive("old-derived.json", [record("lens")])
        self.assertFalse(old["lineage"]["complete"])
        self.assertFalse(
            lineage.development(
                {
                    **development("iris"),
                    "leadResearch": {"version": 2, "libraryHash": ref["sha256"]},
                }
            )["complete"]
        )
        inherited = record("legacy-v2")[3]
        del inherited["baselines"]
        legacy = self.root / "legacy-v2.json"
        legacy.write_text(
            json.dumps({"version": 2, "entries": [], "lineage": inherited})
        )
        legacy_ref = {
            "path": legacy.name,
            "sha256": sha256(legacy.read_bytes()).hexdigest(),
            "lineage": inherited,
        }
        self.assertEqual(
            research_memory.load(self.root, legacy_ref)["lineage"], inherited
        )
        self.assertFalse(lineage.complete(inherited))
        self.assertFalse(lineage.merge([inherited, record("lens")[3]])["complete"])

    def test_content_addressed_reuse_and_tampering(self):
        ref = self.derive("a.json", [record("iris")])
        shared = self.root / ref["path"]
        inode = shared.stat().st_ino
        self.assertEqual(self.derive("b.json", [record("iris")]), ref)
        self.assertEqual(shared.stat().st_ino, inode)
        with self.assertRaisesRegex(ValueError, "already exists"):
            self.derive("a.json", [record("iris")])
        with self.assertRaisesRegex(ValueError, "conflicts"):
            self.derive(ref["path"], [record("iris")])
        forged = deepcopy(ref)
        forged["lineage"]["families"] = [digest("other")]
        with self.assertRaises(ValueError):
            research_memory.load(self.root, forged)
        with self.assertRaises(ValueError):
            research_memory.load(self.root, {k: ref[k] for k in ("path", "sha256")})
        shared.write_text("changed")
        with self.assertRaisesRegex(ValueError, "library changed"):
            self.derive("c.json", [record("iris")])
        self.assertEqual(shared.read_text(), "changed")
        self.assertFalse((self.root / "c.json").exists())
        self.assertFalse((self.root / "c.replay.json").exists())

    def test_policy_binds_full_canonical_lineage(self):
        ref = self.derive("source.json", [record("iris")])
        policy = lead.policy_card(self.owner.config["leadResearch"] | {"library": ref})
        policy["providers"] = {
            "lead": {
                "kind": "openai-compatible",
                "fingerprint": digest("model"),
                "strategyFingerprint": digest("lead"),
            }
        }
        lead_evidence.validate_policy(policy)
        variant = deepcopy(policy)
        variant["libraryLineage"] = record("other")[3]
        self.assertNotEqual(
            lead_strategy_hash(digest("impl"), policy),
            lead_strategy_hash(digest("impl"), variant),
        )
        for invalid in (
            {"complete": 1},
            {"families": []},
            {"originals": ["x"]},
            {"families": ["b" * 64, "a" * 64]},
            {"families": ["a" * 64] * 2},
            {"originals": [[0]]},
            {"extra": True},
        ):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                lead_evidence.validate_policy(
                    policy | {"libraryLineage": policy["libraryLineage"] | invalid}
                )
        del variant["libraryHash"]
        with self.assertRaises(ValueError):
            lead_evidence.validate_policy(variant)

    def test_recomputed_release_gate_blocks_relabel_and_missing_identity(self):
        fixture = fixtures.PromotionTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        data = fixture.write_ref("candidate", fixtures.profile("denoise"), 1)
        card = data["task-card.json"]
        card["identity"]["sources"]["original"] = digest("original.c")
        card["identity"]["baselineHash"] = digest("implementation-normalized")
        library = {
            "libraryHash": digest("library"),
            "libraryLineage": record("iris")[3],
        }
        card["leadResearch"] = library
        args = (
            card["qualification"],
            data["delivery.json"],
            card,
            data["summary.json"],
            data["nodes.json"],
        )
        self.assertEqual(promotion._bundle(args)["gaps"], set())
        for family in ("denoise", "original", "implementation"):
            with self.subTest(family=family):
                library["libraryLineage"] = record(family)[3]
                self.assertIn(
                    "research_evaluation_overlap", promotion._bundle(args)["gaps"]
                )
        del library["libraryLineage"]
        self.assertIn(
            "requires_complete_research_lineage", promotion._bundle(args)["gaps"]
        )
        library["libraryLineage"] = record("other")[3]
        legacy = deepcopy(library["libraryLineage"])
        del legacy["baselines"]
        library["libraryLineage"] = legacy
        self.assertIn(
            "requires_complete_research_lineage", promotion._bundle(args)["gaps"]
        )
        library["libraryLineage"] = record("other")[3]
        del card["identity"]["baselineHash"]
        self.assertIn(
            "requires_complete_research_lineage", promotion._bundle(args)["gaps"]
        )
        card["identity"]["baselineHash"] = digest("implementation-normalized")
        del card["identity"]["sources"]["original"]
        self.assertIn(
            "requires_complete_research_lineage", promotion._bundle(args)["gaps"]
        )
