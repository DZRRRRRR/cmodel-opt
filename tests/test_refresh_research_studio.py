import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from ispopt.explore.engine import fingerprint
from ispopt.studio.__main__ import html_document
from ispopt.studio.data import Names, _diff, _graph, _metrics, _rounds
from scripts.refresh_research_studio import embedded_preview, refresh


def measure(cost):
    return {
        "cost": cost,
        "passes": True,
        "exact": True,
        "error": {"mae": 0, "p99": 0, "max": 0},
    }


def graph(parameter=0):
    return {
        "version": 1,
        "output": "output",
        "nodes": [
            {
                "id": "output",
                "kind": "map",
                "storage": "frame",
                "level": 0,
                "bits": 10,
                "signed": False,
                "t": parameter,
                "body": "return p[0]+p[1];",
                "inputs": [
                    {"source": "current", "dx": 0, "dy": -1},
                    {"source": "current", "dx": 0, "dy": 1},
                ],
            }
        ],
    }


def fixture(stage, group, strategy, cost_offset):
    limits = {"rounds": 3, "batch": 2}
    objective = {
        "selection": "cheapest",
        "graph": {"input_frames": ["current", "reference"], "input_bits": 10},
    }
    baseline = {
        "id": "original",
        "graph": graph(),
        "hash": fingerprint(graph()),
        "status": "baseline",
        "category": "baseline",
        "evaluation": measure(999),
    }
    ledger = {
        "version": 1,
        "task": "matf-arch",
        "limits": limits,
        "objective": objective,
        "baseline": baseline,
        "attempts": [],
        "rounds": [],
        "audit": {"private_marker": "do-not-export"},
    }
    names = Names(public=True)
    original = _graph(
        baseline["graph"], baseline["evaluation"], names, objective=objective
    )
    strategy_group = {
        "id": group,
        "arm": group[:-1],
        "repeat": int(group[-1]),
        "strategy": strategy,
        "audit": {"error": 12, "kept_preview": [4, 5, 6]},
        "attempts": [],
    }
    for index in range(6):
        ident = f"c{index + 1:03}"
        model = graph(index + 1)
        evaluation = measure(900 - index + cost_offset)
        row = {
            "id": ident,
            "round": index // 2 + 1,
            "slot": index % 2 + 1,
            "parent": "original",
            "category": "exact",
            "status": "scored",
            "graph": model,
            "hash": fingerprint(model),
            "evaluation": evaluation,
        }
        ledger["attempts"].append(row)
        rendered = _graph(model, evaluation, names, objective=objective)
        changes = _diff(original, rendered, annotate=True)
        rendered[0].pop("externalInputs")
        strategy_group["attempts"].append(
            {
                **{
                    field: row[field]
                    for field in ("id", "round", "slot", "parent", "category")
                },
                **_metrics(evaluation, names),
                "graph": rendered[0],
                "changes": changes,
                "parentChanges": changes,
                "usableParent": True,
            }
        )
    ledger["rounds"] = [
        {
            "round": index + 1,
            "attempts": [f"c{index * 2 + 1:03}", f"c{index * 2 + 2:03}"],
        }
        for index in range(3)
    ]
    strategy_group["rounds"] = _rounds(
        ledger, {row["id"] for row in ledger["attempts"]}, public=True
    )
    original[0].pop("externalInputs")
    case = {
        "id": stage,
        "stage": stage,
        "phase": "audited",
        "budget": limits,
        "selection": "cheapest",
        "source": "MATF 独立验收归档（合成）",
        "baseline": {**_metrics(baseline["evaluation"], names), "graph": original[0]},
    }
    return case, strategy_group, ledger


class StudioResearchRefreshTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.index = self.root / "docs/studio/index.html"
        self.workflow = self.root / "docs/studio/workflow-v2.html"
        self.sealed = self.root / "examples/workflow/verified-delivery/studio.json"
        self.index.parent.mkdir(parents=True)
        self.sealed.parent.mkdir(parents=True)
        self.private = self.root / "benchmark/results/explore_ab"
        self.preview = {"version": 1, "cases": []}
        for phase, strategy in (
            ("A", "released"),
            ("B", "planner-b"),
            ("C", "planner-c"),
        ):
            groups = []
            for index, arm in enumerate(("direct1", "direct2", "system1", "system2")):
                case, group, ledger = fixture(
                    phase,
                    arm,
                    "direct" if arm.startswith("direct") else strategy,
                    index,
                )
                groups.append(group)
                path = self.private / phase / "ledgers" / f"{arm}.json"
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(json.dumps(ledger), encoding="utf-8")
            self.preview["cases"].append({**case, "groups": groups})
        self.preview["cases"].append(
            {"id": "workflow-1", "groups": [{"id": "single-01", "attempts": []}]}
        )
        self.index.write_text(html_document(self.preview), encoding="utf-8")
        self.workflow.write_text(
            html_document({"version": 1, "cases": []}), encoding="utf-8"
        )
        self.delivery = {"version": 1, "cases": [{"id": "sealed", "image": [1, 2, 3]}]}
        self.sealed.write_text(json.dumps(self.delivery), encoding="utf-8")

    def bytes(self):
        return {
            path: path.read_bytes() for path in (self.index, self.workflow, self.sealed)
        }

    def mutate(self, action, phase="C", group="system2"):
        path = self.private / phase / "ledgers" / f"{group}.json"
        record = json.loads(path.read_text(encoding="utf-8"))
        action(record)
        path.write_text(json.dumps(record), encoding="utf-8")

    def test_adds_only_research_and_renders_the_frozen_delivery_verbatim(self):
        sealed_bytes = self.sealed.read_bytes()
        refresh(self.root)
        result = embedded_preview(self.index)
        for case in result["cases"][:3]:
            for group in case["groups"]:
                research = group.pop("research")
                self.assertEqual(research["version"], 1)
                self.assertEqual(research["status"], "observed")
                self.assertEqual(
                    research["candidates"]["c006"]["parent_id"], "original"
                )
        self.assertEqual(result, self.preview)
        self.assertEqual(embedded_preview(self.workflow), self.delivery)
        self.assertEqual(self.sealed.read_bytes(), sealed_bytes)
        self.assertNotIn("do-not-export", self.index.read_text(encoding="utf-8"))
        refreshed = self.bytes()
        refresh(self.root, check=True)
        refresh(self.root)
        self.assertEqual(self.bytes(), refreshed)

    def test_check_reports_stale_pages_without_writing(self):
        before = self.bytes()
        with self.assertRaisesRegex(ValueError, "out-of-date Studio preview"):
            refresh(self.root, check=True)
        self.assertEqual(before, self.bytes())

    def test_missing_last_ledger_does_not_replace_either_page(self):
        before = self.bytes()
        (self.private / "C/ledgers/system2.json").unlink()
        with self.assertRaises(FileNotFoundError):
            refresh(self.root)
        self.assertEqual(before, self.bytes())

    def test_mismatched_development_cost_is_rejected(self):
        before = self.bytes()
        self.mutate(lambda record: record["attempts"][0]["evaluation"].update(cost=77))
        with self.assertRaisesRegex(ValueError, r"C/system2/c001:.*\(cost\)"):
            refresh(self.root)
        self.assertEqual(before, self.bytes())

    def test_mismatched_parent_is_rejected(self):
        before = self.bytes()
        self.mutate(lambda record: record["attempts"][2].update(parent="c002"))
        with self.assertRaisesRegex(ValueError, r"C/system2/c003:.*\(parent\)"):
            refresh(self.root)
        self.assertEqual(before, self.bytes())

    def test_mismatched_graph_digest_or_public_structure_is_rejected(self):
        before = self.bytes()
        self.mutate(
            lambda record: record["attempts"][0]["graph"]["nodes"][0].update(t=55)
        )
        with self.assertRaisesRegex(ValueError, r"C/system2/c001:.*\(graph digest\)"):
            refresh(self.root)

        def update_hash(record):
            row = record["attempts"][0]
            row["hash"] = fingerprint(row["graph"])

        self.mutate(update_hash)
        with self.assertRaisesRegex(ValueError, r"C/system2/c001:.*\(graph\)"):
            refresh(self.root)
        self.assertEqual(before, self.bytes())


if __name__ == "__main__":
    unittest.main()
