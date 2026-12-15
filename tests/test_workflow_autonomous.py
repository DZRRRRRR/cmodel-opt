"""Exercise frozen autonomous orchestration with small local fixture providers."""

from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from ispopt.explore.engine import Engine, atomic_write, read_json
from ispopt.explore.provider import LocalProvider
from ispopt.workflow.autonomous import Blocked, _exclusive, execute
from ispopt.workflow.experiment import Experiment
from ispopt.workflow.operations import inspect
from ispopt.workflow.project import Project
from ispopt.workflow.worker import WorkerAdapter, WorkerSourceChanged

ADAPTER = """
class Adapter:
    name = "fixture"
    objective = {
        "quality_limits": {"mae": 2, "p99": 4, "max": 5},
        "cost_model": {"unit": "weighted_llvm_ir_proxy"},
        "development": {"seed": "PRIVATE_DEVELOPMENT_SEED"},
    }

    def identity(self):
        return {"fixture": 1}

    def baseline(self):
        graph = {"nodes": [{"id": "secret_node", "body": "PRIVATE_ALGORITHM_BODY"}], "output": "secret_node"}
        return graph, self.evaluate(graph)

    def normalize(self, graph):
        return graph

    def evaluate(self, graph):
        return {"cost": 100 if graph["nodes"][0]["body"] == "PRIVATE_ALGORITHM_BODY" else 80,
                "passes": True, "exact": True, "error": {"mae": 0, "p99": 0, "max": 0}}

    def audit(self, graph, seed):
        result = self.evaluate(graph or self.baseline()[0])
        if graph is not None:
            result.update(passes=False, exact=False, error={"mae": 4, "p99": 5, "max": 6})
        return result, 8


def create(config, root):
    return Adapter()
"""
PROVIDER = """
import json
from pathlib import Path
import sys

root = Path(__file__).parent
request = json.load(sys.stdin)
assert "PRIVATE_DEVELOPMENT_SEED" not in json.dumps(request)
assert "holdout_commitment" not in request["context"]
number = request["context"]["round"]
with (root / "provider-calls.log").open("a") as file:
    file.write(json.dumps({"round": number, "guided": "autonomy" in request["plan"]}) + "\\n")
if (root / "fail").is_file():
    sys.exit(1)
if (root / "fail-once").is_file():
    (root / "fail-once").unlink()
    sys.exit(1)
if (root / "malformed").is_file():
    print("PRIVATE_INVALID_JSON" if number == 1 else '{"candidates":[]}')
    sys.exit(0)
json.dump({"candidates": [{"parent": "original", "hypothesis": "PRIVATE_HYPOTHESIS",
                          "graph": {"nodes": [{"id": "secret_node", "body": f"PRIVATE_PROPOSAL_{number}"}],
                                    "output": "secret_node"}}]}, sys.stdout)
"""


class AutonomousTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.path = Path(temporary.name)
        self.run_dir = self.path / "run"
        self.delivery = self.path / "run-delivery"
        self.project = self.path / "project.json"
        (self.path / "adapter.py").write_text(ADAPTER)
        self.provider = self.path / "provider.py"
        self.provider.write_text(PROVIDER)
        assets = {}
        for asset in (
            "original",
            "iq",
            "train",
            "development",
            "holdout",
            "quality",
            "area_tool",
        ):
            name = f"{asset}.txt"
            (self.path / name).write_text("PRIVATE_RAW_SAMPLE")
            assets[asset] = name
        assets["dependencies"] = ["provider.py"]
        self.config = {
            "version": 1,
            "mode": "single",
            "intent": "smoke",
            "adapter": "trusted:adapter.py:create",
            "assets": assets,
            "strategy": "released",
            "budget": {"rounds": 2, "batch": 1, "repeats": 1},
            "selection": "exact-preferred",
        }
        self.write_project()
        env = patch.dict(
            "os.environ",
            {
                "ISPOPT_PROVIDER_COMMAND": json.dumps(
                    [sys.executable, str(self.provider)]
                ),
            },
        )
        env.start()
        self.addCleanup(env.stop)

    def write_project(self):
        self.project.write_text(json.dumps(self.config))

    def calls(self):
        path = self.path / "provider-calls.log"
        return (
            [json.loads(line) for line in path.read_text().splitlines()]
            if path.exists()
            else []
        )

    def prepare(self):
        return execute(self.run_dir, self.project, "local", True, prepare_only=True)

    def resume(self):
        return execute(self.run_dir, None, None, False)

    def test_preflight_prepare_pair_delivery_privacy_and_idempotence(self):
        self.config["mode"] = "comparison"
        self.write_project()
        card = self.prepare()
        self.assertEqual(self.calls(), [])
        self.assertEqual(card["budget"]["totalSlots"], 4)
        self.assertEqual(card["quality"]["thresholds"], {"mae": 2, "p99": 4, "max": 5})
        self.assertTrue(card["boundaries"]["modelMayReceiveCandidateSource"])
        self.assertEqual(self.resume()["execution"], "delivered")
        self.assertEqual(
            self.calls(),
            [{"round": n, "guided": g} for n in (1, 2) for g in (False, True)],
        )
        events = read_json(self.run_dir / "autonomy.json")["events"]
        sent = [e for e in events if e["kind"] == "provider_attempt"]
        self.assertIn("autonomy", sent[1]["plan"])
        self.assertNotIn("autonomy", sent[0]["plan"])
        summary = read_json(self.delivery / "summary.json")
        studio = read_json(self.delivery / "studio.json")
        self.assertEqual(studio["cases"][0]["autonomy"]["execution"], "delivered")
        self.assertTrue(summary["comparison"]["complete"])
        self.assertEqual(summary["comparison"]["pairs"][0]["winner"], "tie")
        for group in summary["groups"]:
            self.assertTrue(group["acceptance"]["fallback"])
            self.assertEqual(group["acceptance"]["saving_pct"], 0)
        for line in (self.delivery / "SHA256SUMS").read_text().splitlines():
            expected, name = line.split("  ")
            data = (self.delivery / name).read_bytes()
            self.assertEqual(sha256(data).hexdigest(), expected)
            for secret in (b"PRIVATE_", b"decimal_seed", str(self.path).encode()):
                self.assertNotIn(secret, data)
        checksums = (self.delivery / "SHA256SUMS").read_bytes()
        with patch.dict("os.environ", {"ISPOPT_PROVIDER_COMMAND": "null"}):
            self.assertEqual(self.resume()["execution"], "delivered")
            self.assertEqual(
                execute(self.run_dir, self.project, "local", True)["execution"],
                "delivered",
            )
        self.assertEqual(len(self.calls()), 4)
        self.assertEqual((self.delivery / "SHA256SUMS").read_bytes(), checksums)

    def test_transport_retry_and_cached_response_survive_interrupt(self):
        self.prepare()
        (self.path / "fail-once").touch()
        with patch.object(Engine, "_reserve", side_effect=KeyboardInterrupt):
            with self.assertRaisesRegex(Blocked, "interrupted"):
                self.resume()
        self.assertEqual(len(self.calls()), 2)
        self.assertEqual(
            read_json(self.run_dir / "autonomy.json")["execution"], "blocked"
        )
        self.assertEqual(self.resume()["execution"], "delivered")
        self.assertEqual([call["round"] for call in self.calls()], [1, 1, 2])
        ledger = read_json(self.run_dir / "groups/single-01/state.json")
        self.assertEqual([row["id"] for row in ledger["attempts"]], ["c001", "c002"])

    def test_worker_source_drift_blocks_search_and_reuses_received_proposal(self):
        self.prepare()
        with patch.object(
            WorkerAdapter, "evaluate", side_effect=WorkerSourceChanged
        ) as worker:
            with self.assertRaisesRegex(Blocked, "^sandbox_source_changed$"):
                self.resume()
            worker.assert_called_once()
        observed = inspect(self.run_dir)
        self.assertEqual(observed["blocker"], "sandbox_source_changed")
        self.assertEqual(observed["recovery"], "restore_frozen_configuration_then_auto")
        self.assertEqual([call["round"] for call in self.calls()], [1])
        ledger_path = self.run_dir / "groups/single-01/state.json"
        before = read_json(ledger_path)
        self.assertTrue(before["pending"]["response_received"])
        self.assertEqual(before["attempts"][0]["status"], "reserved")
        self.assertNotIn("evaluation", before["attempts"][0])
        self.assertFalse(self.delivery.exists())
        self.assertEqual(self.resume()["execution"], "delivered")
        self.assertEqual([call["round"] for call in self.calls()], [1, 2])
        after = read_json(ledger_path)
        self.assertEqual(
            after["attempts"][0]["proposal"], before["attempts"][0]["proposal"]
        )
        self.assertEqual(
            [row["status"] for row in after["attempts"]], ["scored", "scored"]
        )

    def test_frozen_input_changes_after_prepare_block_before_provider_or_adapter(self):
        self.prepare()
        ledger = self.run_dir / "groups/single-01/state.json"
        prepared_ledger = ledger.read_bytes()
        for asset in ("iq", "development"):
            path = self.path / self.config["assets"][asset]
            original = path.read_bytes()
            if asset == "iq":
                path.write_bytes(original + b"edited fixture IQ")
            else:
                path.unlink()
            try:
                with (
                    self.subTest(asset=asset),
                    patch.object(
                        LocalProvider,
                        "propose",
                        side_effect=AssertionError("provider ran"),
                    ) as provider,
                    patch.object(
                        WorkerAdapter,
                        "__init__",
                        side_effect=AssertionError("worker opened"),
                    ) as worker,
                    patch.object(
                        Project,
                        "load_adapter",
                        side_effect=AssertionError("adapter opened"),
                    ) as adapter,
                ):
                    with self.assertRaisesRegex(Blocked, "^frozen_inputs_changed$"):
                        self.resume()
                    observed = inspect(self.run_dir)
                    self.assertEqual(observed["blocker"], "frozen_inputs_changed")
                    self.assertEqual(
                        observed["recovery"], "restore_frozen_configuration_then_auto"
                    )
                    provider.assert_not_called()
                    worker.assert_not_called()
                    adapter.assert_not_called()
                    self.assertEqual(self.calls(), [])
                    self.assertEqual(ledger.read_bytes(), prepared_ledger)
                    self.assertFalse(self.delivery.exists())
            finally:
                path.write_bytes(original)

    def test_transport_cap_and_provider_drift(self):
        self.prepare()
        (self.path / "fail").touch()
        with self.assertRaisesRegex(Blocked, "provider_retries_exhausted"):
            self.resume()
        self.assertEqual(len(self.calls()), 3)
        with self.assertRaisesRegex(Blocked, "provider_retries_exhausted"):
            self.resume()
        self.assertEqual(len(self.calls()), 3)
        ledger = read_json(self.run_dir / "groups/single-01/state.json")
        self.assertEqual(ledger["attempts"], [])
        self.assertFalse(self.delivery.exists())
        self.provider.write_text(PROVIDER + "\n")
        with self.assertRaisesRegex(Blocked, "provider_changed"):
            self.resume()

    def test_exclusive_run_and_foreign_delivery_are_preserved(self):
        self.prepare()
        with _exclusive(self.run_dir):
            with self.assertRaisesRegex(Blocked, "already_running"):
                self.resume()
        self.delivery.mkdir()
        existing = self.delivery / "existing.txt"
        existing.write_text("protected")
        with self.assertRaisesRegex(Blocked, "delivery_conflict"):
            self.resume()
        self.assertEqual(existing.read_text(), "protected")
        self.assertEqual(self.calls(), [])

    def test_task_card_tampering_and_manual_slots_are_blocked(self):
        self.prepare()
        path = self.run_dir / "autonomy.json"
        original = read_json(path)
        changed = read_json(path)
        changed["taskCard"]["budget"]["rounds"] = 999
        changed["taskCard"]["extra"] = "PRIVATE_INSERTION"
        atomic_write(path, changed)
        with self.assertRaisesRegex(Blocked, "task_card_changed"):
            self.resume()
        atomic_write(path, original)
        experiment = Experiment(self.run_dir)
        experiment.search("ask", "single-01")
        experiment.search("tell", "single-01", {"candidates": []})
        with self.assertRaisesRegex(Blocked, "external_round"):
            self.resume()
        self.assertEqual(self.calls(), [])

    def test_cli_blocks_mutation_but_allows_status_and_report(self):
        self.prepare()
        for command in ("ask", "tell", "run", "resume", "lock", "audit"):
            extra = {"tell": ["-"], "run": ["--provider", "local"]}.get(command, [])
            with self.subTest(command=command):
                result = subprocess.run(
                    [
                        sys.executable,
                        "-m",
                        "ispopt.workflow",
                        command,
                        str(self.run_dir),
                        *extra,
                    ],
                    input="",
                    capture_output=True,
                    text=True,
                )
                self.assertEqual(result.returncode, 2)
                self.assertIn("autonomous_run", result.stderr)
        for command in ("status", "report"):
            with self.subTest(command=command):
                result = subprocess.run(
                    [
                        sys.executable,
                        "-m",
                        "ispopt.workflow",
                        command,
                        str(self.run_dir),
                    ],
                    capture_output=True,
                    text=True,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.calls(), [])

    def test_cached_provider_response_cannot_authorize_an_unrelated_manual_batch(self):
        self.prepare()
        with patch.object(Engine, "_reserve", side_effect=KeyboardInterrupt):
            with self.assertRaisesRegex(Blocked, "interrupted"):
                self.resume()
        self.assertEqual(len(self.calls()), 1)
        Experiment(self.run_dir).search("tell", "single-01", {"candidates": []})
        with self.assertRaisesRegex(Blocked, "external_round"):
            self.resume()
        self.assertFalse(self.delivery.exists())
        self.assertEqual(len(self.calls()), 1)

    def test_interrupted_audit_falls_back_without_a_second_evaluator_call(self):
        self.prepare()
        original_audit = Engine.audit
        calls = []

        def interrupt(engine):
            calls.append(engine.directory.name)
            with engine.open() as record:
                record["audit"] = {"status": "running"}
                engine.save(record)
            raise KeyboardInterrupt

        with patch.object(Engine, "audit", interrupt):
            with self.assertRaisesRegex(Blocked, "interrupted"):
                self.resume()
        self.assertEqual(calls, ["single-01"])
        self.assertEqual(self.resume()["execution"], "delivered")
        acceptance = read_json(self.delivery / "summary.json")["groups"][0][
            "acceptance"
        ]
        self.assertEqual(acceptance["outcome"], "interrupted")
        self.assertTrue(acceptance["fallback"])
        self.assertIsNone(acceptance["sample_count"])
        self.assertEqual(acceptance["saving_pct"], 0)
        self.assertIs(Engine.audit, original_audit)

    def test_worker_source_drift_blocks_open_audit_then_recovers_without_remeasurement(
        self,
    ):
        self.prepare()
        with patch.object(
            WorkerAdapter, "audit", side_effect=WorkerSourceChanged
        ) as worker:
            with self.assertRaisesRegex(Blocked, "^sandbox_source_changed$"):
                self.resume()
            observed = inspect(self.run_dir)
            self.assertEqual(observed["blocker"], "sandbox_source_changed")
            self.assertEqual(
                observed["recovery"], "restore_frozen_configuration_then_auto"
            )
            group = self.run_dir / "groups/single-01"
            self.assertEqual(
                read_json(group / "state.json")["audit"], {"status": "running"}
            )
            self.assertFalse((group / "audit.json").exists())
            self.assertFalse(self.delivery.exists())
            self.assertEqual(self.resume()["execution"], "delivered")
            worker.assert_called_once()
        self.assertEqual([call["round"] for call in self.calls()], [1, 2])
        acceptance = read_json(self.delivery / "summary.json")["groups"][0][
            "acceptance"
        ]
        self.assertEqual(acceptance["outcome"], "interrupted")
        self.assertEqual(acceptance["retained"], "original")
        self.assertTrue(acceptance["fallback"])
        self.assertIsNone(acceptance["sample_count"])

    def test_after_atomic_publish_resume_reuses_bundle(self):
        self.prepare()
        original = Path.rename

        def publish_and_interrupt(path, target):
            result = original(path, target)
            if target == self.delivery.resolve():
                raise KeyboardInterrupt
            return result

        with patch.object(Path, "rename", publish_and_interrupt):
            with self.assertRaisesRegex(Blocked, "interrupted"):
                self.resume()
        before = (self.delivery / "SHA256SUMS").read_bytes()
        with patch.object(
            Engine, "audit", side_effect=AssertionError("must not audit again")
        ):
            self.assertEqual(self.resume()["execution"], "delivered")
        self.assertEqual((self.delivery / "SHA256SUMS").read_bytes(), before)
        self.assertEqual(
            read_json(self.run_dir / "autonomy.json")["execution"], "delivered"
        )

    def test_malformed_and_empty_slots_match_the_received_batch(self):
        self.prepare()
        (self.path / "malformed").touch()
        self.assertEqual(self.resume()["execution"], "delivered")
        ledger = read_json(self.run_dir / "groups/single-01/state.json")
        self.assertEqual(
            [row["category"] for row in ledger["attempts"]], ["invalid", "invalid"]
        )
        self.assertEqual(ledger["attempts"][1]["reason"], "missing candidate")
        self.assertEqual(
            read_json(self.delivery / "summary.json")["groups"][0]["acceptance"][
                "outcome"
            ],
            "passed",
        )
        self.assertNotIn(
            "PRIVATE_INVALID_JSON", (self.delivery / "studio.json").read_text()
        )
