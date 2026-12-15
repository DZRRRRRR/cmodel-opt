"""Operational commands against static software fixtures only."""

import fcntl
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from ispopt.explore.engine import atomic_write
from ispopt.workflow import operations
from ispopt.workflow.project import Project

SECRET = "private-value-should-not-appear"


class OperationsTest(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name)

    def cli(self, *args):
        return subprocess.run(
            [sys.executable, "-m", "ispopt.workflow", *map(str, args)],
            capture_output=True,
            text=True,
            timeout=5,
        )

    def test_scaffold_copies_only_expected_assets_and_refuses_existing_path(self):
        target = self.folder / "independent"
        result = operations.scaffold(target)
        self.assertEqual(result["intent"], "smoke")
        self.assertEqual(
            {path.name for path in target.iterdir()},
            set(operations.SMOKE_FILES) | {"README.md"},
        )
        project = Project.load(target / "project.json")
        self.assertTrue(
            all(
                path.is_relative_to(target.resolve()) for path in project.paths.values()
            )
        )
        self.assertTrue(project.frozen())
        self.assertEqual(target.stat().st_mode & 0o777, 0o700)
        before = (target / "original.c").read_bytes()
        again = self.cli("scaffold", target)
        self.assertEqual(again.returncode, 2)
        self.assertIn("scaffold_exists", again.stderr)
        self.assertEqual((target / "original.c").read_bytes(), before)
        link = self.folder / "link"
        link.symlink_to(target, target_is_directory=True)
        with self.assertRaises(FileExistsError):
            operations.scaffold(link)

    def test_doctor_reports_identity_split_coverage_and_never_runs_plugin(self):
        target = self.folder / "owner"
        operations.scaffold(target)
        manifest = target / "project.json"
        config = json.loads(manifest.read_bytes())
        config["intent"] = "exploration"
        config["assets"]["development"] = config["assets"]["train"]
        manifest.write_text(json.dumps(config))
        path = target / "adapter.py"
        path.write_text(f"raise RuntimeError({SECRET!r})")
        provider = target / "provider.py"
        provider.write_text(f"raise RuntimeError({SECRET!r})")
        env = {"ISPOPT_PROVIDER_COMMAND": json.dumps([sys.executable, str(provider)])}
        with patch.dict(os.environ, env):
            report = operations.doctor(manifest, "local")
        self.assertEqual(report["status"], "checked")
        self.assertEqual(report["project"]["totalSlots"], 2)
        self.assertEqual(report["project"]["declaredDependencies"], 1)
        self.assertEqual(report["provider"]["state"], "configured")
        self.assertEqual(report["assets"]["train"], report["assets"]["development"])
        self.assertTrue(report["project"]["requiresTrustLocalAdapter"])
        self.assertIn(
            "split_identity_overlap", {item["code"] for item in report["warnings"]}
        )
        self.assertNotIn(SECRET, json.dumps(report))
        self.assertNotIn(str(target), json.dumps(report))
        self.assertNotIn("adapter.py", json.dumps(report))

    def test_doctor_redacts_invalid_config_and_handles_unavailable_assets(self):
        target = self.folder / "owner"
        operations.scaffold(target)
        (target / "quality.json").unlink()
        with patch.dict(os.environ, {"ISPOPT_PROVIDER_COMMAND": "[invalid " + SECRET}):
            report = operations.doctor(target / "project.json", "local")
        self.assertEqual(report["provider"]["state"], "invalid")
        self.assertEqual(report["status"], "blocked")
        self.assertTrue(any(row.get("role") == "quality" for row in report["blockers"]))
        self.assertNotIn(SECRET, json.dumps(report))
        with patch.dict(
            os.environ,
            {
                "ISPOPT_OPENAI_URL": "https://example.invalid/v1/chat/completions",
                "ISPOPT_OPENAI_MODEL": SECRET,
                "ISPOPT_OPENAI_API_KEY": SECRET,
            },
        ):
            report = operations.doctor(target / "project.json", "openai-compatible")
        self.assertEqual(report["provider"]["state"], "configured")
        self.assertNotIn("example.invalid", json.dumps(report))
        self.assertNotIn(SECRET, json.dumps(report))

    def make_run(self):
        run = self.folder / "run"
        groups = [
            {"id": f"{arm}-01", "arm": arm, "repeat": 1, "strategy": strategy}
            for arm, strategy in (("direct", "direct"), ("system", "released"))
        ]
        metadata = {
            "version": 1,
            "phase": "search",
            "protocol_hash": "digest",
            "project_dir": SECRET,
            "config": {
                "mode": "comparison",
                "strategy": "released",
                "budget": {"rounds": 2, "batch": 1, "repeats": 1},
            },
            "groups": groups,
        }
        pending = {"round": 1, "response_received": False, "provider_errors": []}
        state = {
            "version": 1,
            "limits": {"rounds": 2, "batch": 1},
            "audit": None,
            "attempts": [],
            "rounds": [],
            "locked": None,
            "pending": pending,
        }
        for group in groups:
            folder = run / "groups" / group["id"]
            folder.mkdir(parents=True)
            atomic_write(folder / "state.json", state)
        atomic_write(run / "experiment.json", metadata)
        event = {
            "kind": "provider_attempt",
            "group": "system-01",
            "round": 1,
            "retry": 1,
            "disposition": "dispatching",
            "plan": SECRET,
        }
        journal = {
            "version": 1,
            "journalRevision": 3,
            "protocolHash": "digest",
            "execution": "running",
            "provider": {"kind": "local"},
            "events": [event],
        }
        atomic_write(run / "autonomy.json", journal)
        return run, metadata, state, journal

    def test_inspect_does_not_wait_for_writer_and_projects_recorded_attempt(self):
        run, _, _, _ = self.make_run()
        with (run / ".workflow.lock").open("a") as guard:
            fcntl.flock(guard, fcntl.LOCK_EX)
            result = self.cli("inspect", run)
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["progress"]["totalSlots"], 4)
        self.assertEqual(report["groups"][1]["pending"]["stage"], "dispatch_recorded")
        self.assertFalse(report["groups"][1]["pending"]["retryExhausted"])
        self.assertEqual(report["recovery"], "auto_after_current_writer_exits")
        self.assertEqual(report["activity"], "recorded_state_only")
        self.assertNotIn(SECRET, result.stdout)

    def test_inspect_reads_engine_progress_and_ignores_partial_audit_evidence(self):
        run, metadata, state, journal = self.make_run()
        metadata["phase"] = "auditing"
        atomic_write(run / "experiment.json", metadata)
        lock = {"id": "c001", "cost": 7, "hash": "candidate", "require_exact": True}
        state.update(
            pending=None,
            rounds=[{}, {}],
            attempts=[{}, {}],
            baseline={"evaluation": {"cost": 10}},
            locked=lock,
            audit={
                "status": "failed",
                "retained": "original",
                "retained_cost": 10,
                "locked": lock,
                "decimal_seed": SECRET,
                "reason": SECRET,
            },
        )
        for group in metadata["groups"]:
            folder = run / "groups" / group["id"]
            atomic_write(folder / "state.json", state)
            (folder / "audit.json").symlink_to("/dev/zero")
            (folder / ".holdout.seed").symlink_to("/dev/zero")
        report = operations.inspect(run)
        self.assertEqual(report["progress"]["completedRounds"], 4)
        self.assertEqual(report["groups"][0]["acceptance"], "pending")
        self.assertIsNone(report["groups"][0]["retained"])
        metadata["phase"] = "audited"
        journal["execution"] = "delivered"
        atomic_write(run / "experiment.json", metadata)
        atomic_write(run / "autonomy.json", journal)
        report = operations.inspect(run)
        self.assertEqual(report["groups"][0]["acceptance"], "execution_error")
        self.assertEqual(report["groups"][0]["retained"], "original")
        self.assertEqual(report["recovery"], "verify_delivery")
        self.assertNotIn(SECRET, json.dumps(report))

    def test_inspect_reports_retry_exhaustion_and_rejects_unsafe_paths(self):
        run, metadata, _, journal = self.make_run()
        journal.update(execution="blocked", reason="provider_retries_exhausted")
        journal["events"][0].update(
            kind="provider_result", retry=3, disposition="transport_error"
        )
        atomic_write(run / "autonomy.json", journal)
        report = operations.inspect(run)
        self.assertEqual(report["blocker"], "provider_retries_exhausted")
        self.assertTrue(report["groups"][1]["pending"]["retryExhausted"])
        self.assertEqual(report["recovery"], "retry_budget_spent")

        ledger = run / "groups" / "system-01" / "state.json"
        ledger.unlink()
        ledger.symlink_to("/dev/zero")
        result = self.cli("inspect", run)
        self.assertEqual(result.returncode, 2)
        self.assertNotIn("/dev/zero", result.stdout)
        metadata["groups"][1]["id"] = "../../" + SECRET
        atomic_write(run / "experiment.json", metadata)
        result = self.cli("inspect", run)
        self.assertEqual(result.returncode, 2)
        self.assertEqual(json.loads(result.stdout)["code"], "invalid_run_groups")
        self.assertNotIn(SECRET, result.stdout)

    def test_inspect_retries_changed_snapshot_and_reports_persistent_churn(self):
        run, _, _, _ = self.make_run()
        result = self.cli("inspect", run, "--format", "markdown")
        self.assertEqual(result.returncode, 0)
        self.assertIn("Workflow inspection", result.stdout)
        real_stamp = operations._current_stamp
        observations = 0

        def stamp(fd, name):
            nonlocal observations
            observations += 1
            return None if observations == 1 else real_stamp(fd, name)

        with patch.object(operations, "_current_stamp", side_effect=stamp):
            self.assertEqual(operations.inspect(run)["status"], "observed")
        with patch.object(operations, "_current_stamp", return_value=None):
            with self.assertRaisesRegex(operations.SnapshotError, "snapshot_changing"):
                operations.inspect(run)

    def test_inspect_rejects_fifo_and_cli_preserves_manual_write_guard(self):
        run, _, _, _ = self.make_run()
        result = self.cli("ask", run, "--group", "direct-01")
        self.assertEqual(result.returncode, 2)
        self.assertIn("autonomous_run", result.stderr)
        ledger = run / "groups" / "system-01" / "state.json"
        ledger.unlink()
        os.mkfifo(ledger)
        result = self.cli("inspect", run)
        self.assertEqual(result.returncode, 2)
        self.assertEqual(json.loads(result.stdout)["code"], "unsafe_run_ledger")
