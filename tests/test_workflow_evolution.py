"""Exercise evolution and transfer using a sealed synthetic comparison run."""

from contextlib import redirect_stdout
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
import runpy
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from ispopt.workflow import (
    cycle,
    evolution,
    lab_experiment,
    research_memory,
    strategy_replay,
)
from scripts import lead_demo as demo


_ROOT = Path(__file__).resolve().parents[1]
_FIXTURE = _ROOT / "tests/test_workflow_lead_comparison.py"
_PRIVATE_MARKERS = ("LEAD_SYNTHETIC_AUDIT", "LEAD_DEMO_PRIVATE_PROSE")
_GROUP = "system-01"
_TARGET = {
    "kind": "node",
    "node": "point",
    "bindings": {"x": "p[0]", "y": "p[1]"},
    "variables": {"x": [0, 63], "y": [0, 63]},
}


def _read(path):
    return json.loads(path.read_text(encoding="utf-8"))


class StrategyReplayTests(unittest.TestCase):
    def test_cycle_command_exposes_blocked_without_activation(self):
        output = StringIO()
        report = {"decision": "blocked", "selected": None}
        args = ["cycle", "plan.json", "work", "--trust-local-adapter"]
        with (
            patch.object(cycle, "run", return_value=report) as run,
            redirect_stdout(output),
        ):
            self.assertEqual(evolution.main(args), 1)
        run.assert_called_once_with(Path("plan.json"), Path("work"), trust=True)
        self.assertEqual(json.loads(output.getvalue()), report)

    def test_library_collects_only_canonical_node_programs_and_retains_counterexamples(
        self,
    ):
        proof = {
            "status": "counterexample",
            "checked": 4096,
            "max_error": 1,
            "violating_rows": 1,
            "witness": {
                "inputs": {"x": 0, "y": 1},
                "reference": 704233,
                "alternative": 704234,
            },
        }
        node = {
            "action": "program",
            "target": _TARGET,
            "tolerance": 0,
            "code": "result = y - x  # PRIVATE_COMMENT_MARKER",
            "purpose": "PRIVATE_PROSE_MARKER",
        }
        trace = node | {
            "target": {"kind": "trace", "bindings": {"x": "PRIVATE_COLUMN"}},
            "code": "result = x",
        }
        history = [
            {
                "round": 1,
                "records": [
                    {"id": "r1a1", "proposal": node, "evidence": proof},
                    {"id": "r1a2", "proposal": trace, "evidence": proof},
                ],
                "engineering": [
                    {
                        "selected": ["r1a1"],
                        "attribution": {"diagnosis": "cost_transfer"},
                    }
                ],
            }
        ]
        library, skipped = research_memory.collect([("a" * 64, _GROUP, history)])
        (entry,) = library["entries"]
        self.assertEqual(skipped, 0)
        self.assertEqual(entry["code"], "result = y - x")
        self.assertEqual(entry["observations"][0]["witness"], {"x": 0, "y": 1})
        self.assertEqual(entry["observations"][0]["diagnoses"], ["cost_transfer"])
        self.assertEqual(entry["observations"][0]["status"], "counterexample")
        for private in ("PRIVATE_", "704233", "704234"):
            self.assertNotIn(private, json.dumps(library))

    def test_same_turn_cannot_influence_choice_and_groups_start_fresh(self):
        engineering = {
            "round": 1,
            "engineering": [{"verdict": "missed"}],
            "records": [],
        }
        rejected = {
            "round": 1,
            "engineering": [],
            "records": [{"evidence": {"status": "counterexample"}}],
        }
        next_turn = {"round": 2, "engineering": [], "records": []}
        empty = {"round": 1, "engineering": [], "records": []}
        initial = strategy_replay.replay([[engineering, next_turn], [empty]])
        changed = strategy_replay.replay([[rejected, next_turn], [empty]])
        self.assertEqual(
            initial["rounds"][0]["choices"], changed["rounds"][0]["choices"]
        )
        self.assertNotEqual(
            initial["rounds"][0]["observed"], changed["rounds"][0]["observed"]
        )
        self.assertEqual(initial["rounds"][1]["choices"]["adaptive"], "cost_first")
        self.assertEqual(
            changed["rounds"][1]["choices"]["adaptive"], "counterexample_first"
        )
        self.assertEqual(
            initial["rounds"][2]["choices"], initial["rounds"][0]["choices"]
        )
        self.assertEqual(
            changed["rounds"][2]["choices"], changed["rounds"][0]["choices"]
        )
        self.assertEqual([row["prefixRounds"] for row in changed["rounds"]], [0, 1, 0])
        self.assertEqual(changed["scope"], "prefix_replay_no_counterfactual_gain")


class EvolutionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temporary = TemporaryDirectory(prefix="evolution-test-")
        cls.addClassCleanup(temporary.cleanup)
        cls.root = Path(temporary.name).resolve()
        cls.fixture = runpy.run_path(str(_FIXTURE))["run_fixture"](
            cls.root, version=2, contract=True
        )
        cls.project = cls.fixture["project"]
        cls.run_path = cls.fixture["run"]
        cls.delivery = cls.fixture["delivery"]
        cls.delivery_hash = cls.fixture["result"]["sha256sums_sha256"]
        cls.group = cls.run_path / "groups" / _GROUP

    def _output(self, tag):
        return self.project.with_name(f"evolved-{tag}.json")

    def _source(self):
        return self.run_path, self.delivery_hash

    def _library(self, output, label):
        ref = _read(output)["leadResearch"]["library"]
        self.assertEqual(ref["path"], f"library-{label['libraryHash']}.json")
        self.assertEqual(ref["path"], label["libraryFile"])
        return research_memory.load(self.project.parent, ref)

    def test_evolves_verified_comparison_and_transfers_without_providers(self):
        output = self._output("transfer")
        before = (self.root / "calls.jsonl").read_bytes()
        source_before = self.project.read_bytes()
        result = evolution.propose(self.project, output, [self._source()])
        manifest = _read(output)
        self.assertEqual(manifest["mode"], "comparison")
        self.assertEqual(manifest["leadResearch"]["version"], 2)
        self.assertEqual(self.project.read_bytes(), source_before)
        library = self._library(output, result)
        self.assertEqual(library["version"], 2)
        self.assertFalse(library["lineage"]["complete"])
        self.assertGreaterEqual(result["entries"], 1)
        self.assertEqual(result["entries"], len(library["entries"]))
        self.assertTrue(output.with_suffix(".replay.json").is_file())
        self.assertNotEqual(output.with_suffix(".replay.json").read_bytes(), b"")
        for path in (
            output,
            output.parent / result["libraryFile"],
            output.with_suffix(".replay.json"),
        ):
            body = path.read_text(encoding="utf-8")
            for marker in _PRIVATE_MARKERS:
                self.assertNotIn(marker, body)

        entry = library["entries"][0]
        proposal = {
            "action": "transfer",
            "entry": entry["id"],
            "target": _TARGET,
            "parents": [],
            "purpose": "Recheck the transferred local law.",
        }
        graph = _read(self.group / "state.json")["baseline"]["graph"]
        match = research_memory.transfer(graph, library, proposal)
        self.assertEqual(match["status"], "supported")
        transferred = {"id": "r1a1", "proposal": proposal, "evidence": match}
        revision = {
            "action": "program",
            "target": _TARGET,
            "parents": ["r1a1"],
            "tolerance": 0,
            "code": "result = ((y+2)//4) - ((x+2)//4) + (x == 0)",
        }
        paired = lab_experiment.run(graph, {}, revision, [transferred])
        self.assertEqual(paired["status"], "counterexample")
        self.assertEqual(paired["comparison"]["status"], "paired")
        self.assertEqual(paired["comparison"]["regressed"], 64)
        self.assertEqual(paired["comparison"]["both_pass"], 4096 - 64)
        changed_graph = json.loads(json.dumps(graph))
        changed_graph["nodes"][-1]["body"] = (
            "return ((p[1] + 2) / 4) - ((p[0] + 2) / 4) + 1;"
        )
        mismatch = research_memory.transfer(changed_graph, library, proposal)
        self.assertEqual(mismatch["status"], "counterexample")
        self.assertEqual(mismatch["checked"], match["checked"])
        missing = research_memory.transfer(
            graph, library, proposal | {"entry": "unknown"}
        )
        self.assertEqual(missing["status"], "unavailable")
        missing_transfer = transferred | {"evidence": missing}
        rerun = lab_experiment.run(graph, {}, revision, [missing_transfer])
        self.assertEqual(rerun["comparison"]["status"], "no_previous_reading")
        self.assertEqual((self.root / "calls.jsonl").read_bytes(), before)

    def test_wrong_anchor_and_duplicate_sources_are_rejected(self):
        cases = [
            ("wrong-anchor", [(self.run_path, "f" * 64)]),
            ("duplicate", [self._source(), self._source()]),
        ]
        for tag, sources in cases:
            with self.subTest(tag=tag):
                output = self._output(tag)
                libraries = set(output.parent.glob("library-*.json"))
                with self.assertRaises(ValueError):
                    evolution.propose(self.project, output, sources)
                self.assertFalse(output.exists())
                self.assertEqual(set(output.parent.glob("library-*.json")), libraries)
                self.assertFalse(output.with_suffix(".replay.json").exists())

    def test_private_prototype_drift_is_rejected_under_unchanged_public_anchor(self):
        record = self.group / "lead-02-02.json"
        saved = record.read_bytes()
        source_anchor = sha256((self.delivery / "SHA256SUMS").read_bytes()).hexdigest()
        data = _read(record)
        data["proposal"]["code"] += "\n# modified local notebook"
        output = self._output("changed-record")
        record.write_text(json.dumps(data), encoding="utf-8")
        try:
            with self.assertRaises(ValueError):
                evolution.propose(self.project, output, [self._source()])
            self.assertFalse(output.exists())
            self.assertEqual(source_anchor, self.delivery_hash)
        finally:
            record.write_bytes(saved)

    def test_cli_candidate_can_reload_with_pinned_library_and_complete(self):
        output = self._output("reload")
        env = self.fixture["env"]
        result = demo.cli(
            env, "evolve", "propose", self.project, output, "--source", *self._source()
        )
        replay = _read(output.with_suffix(".replay.json"))
        self.assertEqual(replay, result)
        self.assertEqual(
            replay["scope"], "candidate_only_requires_independent_qualification"
        )
        manifest = _read(output)
        self.assertEqual(
            manifest["leadResearch"]["library"]["sha256"], result["libraryHash"]
        )
        candidate_run = self.root / "reloaded-candidate"
        card = demo.cli(
            env,
            "prepare",
            candidate_run,
            output,
            "--provider",
            "local",
            "--trust-local-adapter",
            "--isolation",
            "process",
        )
        self.assertEqual(card["leadResearch"]["libraryHash"], result["libraryHash"])
        self.assertEqual(
            card["leadResearch"]["libraryLineage"],
            manifest["leadResearch"]["library"]["lineage"],
        )
        candidate = demo.cli(env, "auto", candidate_run)
        self.assertEqual(candidate["execution"], "delivered")
        verification = demo.cli(
            env,
            "verify",
            candidate_run.with_name(candidate_run.name + "-delivery"),
            "--expected-sha256",
            candidate["sha256sums_sha256"],
        )
        self.assertTrue(verification["passed"])

    def test_activation_gate_blocks_before_access_and_conflict_never_overwrites(self):
        candidate, output = self._output("activate-candidate"), self._output("active")
        matrix = self.root / "mock-matrix.json"
        result = {"decision": "blocked", "selected": None}
        with patch.object(evolution.promotion, "promote", return_value=result):
            self.assertEqual(
                evolution.activate(matrix, candidate, self.project, output, "local"),
                {"decision": "blocked", "selected": None, "activated": False},
            )
        self.assertFalse(output.exists())

        evolution.propose(self.project, candidate, [self._source()])

        def preview(project, _):
            is_candidate = "library" in project.config["leadResearch"]
            return {"strategyHash": ("a" if is_candidate else "b") * 64}

        promoted = {
            "decision": "promote",
            "candidate": {"strategyHash": "a" * 64},
            "fallback": {"strategyHash": "b" * 64},
            "selected": {"strategyHash": "a" * 64},
        }
        with patch.object(
            evolution.autonomous, "preview_identity", side_effect=preview
        ):
            mismatch = promoted | {"candidate": {"strategyHash": "c" * 64}}
            with patch.object(evolution.promotion, "promote", return_value=mismatch):
                with self.assertRaisesRegex(ValueError, "identity mismatch"):
                    evolution.activate(matrix, candidate, self.project, output, "local")
            self.assertFalse(output.exists())
            with patch.object(evolution.promotion, "promote", return_value=promoted):
                output.write_text("existing operator data", encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "output conflict"):
                    evolution.activate(matrix, candidate, self.project, output, "local")
                self.assertEqual(
                    output.read_text(encoding="utf-8"), "existing operator data"
                )
                output.unlink()
                selected = evolution.activate(
                    matrix, candidate, self.project, output, "local"
                )
                self.assertTrue(selected["activated"])
                self.assertEqual(_read(output)["mode"], "single")
                self.assertEqual(
                    evolution.activate(
                        matrix, candidate, self.project, output, "local"
                    ),
                    selected,
                )

    def test_cycle_generates_pinned_candidate_resumes_and_rejects_plan_drift(self):
        plan = self.root / "cycle-plan.json"
        workspace = self.root / "cycle-workspace"
        controls = {
            "version": 1,
            "provider": "local",
            "isolation": "process",
            "activation": "active.json",
            "sources": [{"run": self.run_path.name, "sha256": self.delivery_hash}],
            "evaluations": [
                {"fallback": self.project.relative_to(self.root).as_posix()}
            ],
        }
        plan.write_text(json.dumps(controls), encoding="utf-8")
        before = (self.root / "calls.jsonl").read_bytes()
        with patch.object(
            cycle.campaign,
            "run",
            return_value={"decision": "blocked", "selected": None},
        ) as qualify:
            first = cycle.run(plan, workspace, trust=True)
            self.assertEqual(first["decision"], "blocked")
            self.assertGreater(first["proposed"]["entries"], 0)
            generated = self.root / f"campaign-{first['generation']}.json"
            qualify.assert_called_once_with(
                generated, workspace / "qualification", trust=True
            )
            derived = _read(generated)
            (pair,) = derived["evaluations"]
            self.assertEqual(pair["fallback"], controls["evaluations"][0]["fallback"])
            self.assertNotIn("sources", derived)
            candidate = self.root / pair["candidate"]
            raw = candidate.read_bytes()
            self.assertEqual(
                _read(candidate)["leadResearch"]["library"]["sha256"],
                first["proposed"]["libraryHash"],
            )
            self.assertEqual(cycle.run(plan, workspace, trust=True), first)
            self.assertEqual(candidate.read_bytes(), raw)
            self.assertEqual(qualify.call_count, 2)

            plan.write_text(
                json.dumps(controls | {"activation": "changed.json"}), encoding="utf-8"
            )
            with self.assertRaisesRegex(ValueError, "evidence changed"):
                cycle.run(plan, workspace, trust=True)
            self.assertEqual(qualify.call_count, 2)
            self.assertEqual(candidate.read_bytes(), raw)
            self.assertEqual((self.root / "calls.jsonl").read_bytes(), before)
