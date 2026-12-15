"""Worker tests using only temporary stdlib adapters and synthetic strings."""

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch

from ispopt.workflow import worker
from ispopt.workflow.project import Project


FIXTURE = """
import os
from pathlib import Path
import socket
import time

def can_read(path):
    try:
        Path(path).read_bytes()
        return True
    except OSError:
        return False

class Adapter:
    name = 'temporary-worker'
    objective = {'description': 'pure software fixture'}

    def __init__(self, config, project_dir):
        self.holdout = project_dir / config['assets']['holdout']

    def identity(self):
        return {'isolated': True}

    def normalize(self, graph):
        return graph

    def baseline(self):
        return {'nodes': []}, self.evaluate({})

    def evaluate(self, graph):
        if graph.get('slow'):
            time.sleep(5)
        if graph.get('crash'):
            os._exit(17)
        if graph.get('error'):
            raise ValueError('offline witness')
        if graph.get('large'):
            return 'x' * (9 * 1024 * 1024)
        graph_file = graph.get('private', '/nonexistent')
        pid = os.getpid()
        host_network_blocked = True
        if graph.get('check_network'):
            try:
                with socket.socket() as sock:
                    host_network_blocked = sock.connect_ex(('127.0.0.1', graph['check_network'])) != 0
            except (PermissionError, OSError):
                pass
        return {
            'passes': True, 'exact': True, 'cost': 1,
            'error': {'mae': 0, 'p99': 0, 'max': 0},
            'diagnostics': {
                'pid': pid, 'credential': os.environ.get('WORKER_TEST_SECRET'),
                'holdout_present': can_read(self.holdout),
                'private_present': can_read(graph_file),
                'host_network_blocked': host_network_blocked,
            },
        }

    def audit(self, graph, seed):
        if seed == 99:
            raise ValueError('private-audit-diagnostic')
        return {'seed_seen': seed, 'holdout_seen': can_read(self.holdout)}, 1

    def failure_guidance(self, error, graph, delta):
        return {'witness': str(error)}

def create_adapter(config, project_dir):
    return Adapter(config, project_dir)
"""


class WorkerTest(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name).resolve()
        project = self.folder / "owner"
        project.mkdir()
        config = {
            "version": 1,
            "mode": "single",
            "intent": "smoke",
            "adapter": "trusted:adapter.py:create_adapter",
            "assets": {},
            "strategy": "direct",
            "budget": {"rounds": 1, "batch": 1, "repeats": 1},
            "selection": "exact-preferred",
        }
        for role in (
            "original",
            "iq",
            "train",
            "development",
            "holdout",
            "quality",
            "area_tool",
        ):
            path = role + ".txt"
            config["assets"][role] = path
            (project / path).write_text(role)
        (project / "adapter.py").write_text(FIXTURE)
        self.manifest = project / "project.json"
        self.manifest.write_text(json.dumps(config))
        self.project = Project.load(self.manifest)
        self.config = config
        self.private = self.folder / "private-run" / "other-group.txt"
        self.private.parent.mkdir()
        self.private.write_text("private-synthetic-value")

    def adapter(self, mode="process", *, timeout=5):
        return worker.WorkerAdapter(
            self.project,
            trust_plugin=True,
            policy={"mode": mode, "timeoutSeconds": timeout},
            private_paths=(self.private.parent,),
        )

    def test_process_compatibility_and_minimal_environment(self):
        with patch.dict(os.environ, {"WORKER_TEST_SECRET": "do-not-inherit"}):
            adapter = self.adapter()
            graph, result = adapter.baseline()
            self.assertEqual(adapter.name, "temporary-worker")
            self.assertEqual(adapter.identity(), {"isolated": True})
            self.assertEqual(adapter.normalize(graph), graph)
            self.assertTrue(result["passes"])
            detail = adapter.evaluate({})["diagnostics"]
            self.assertIsNone(detail["credential"])
            self.assertNotEqual(detail["pid"], os.getpid())
            self.assertNotEqual(detail["pid"], result["diagnostics"]["pid"])
            # The process tier preserves trusted local file behavior.
            self.assertTrue(detail["holdout_present"])
            self.assertEqual(
                adapter.audit(None, 77), [{"seed_seen": 77, "holdout_seen": True}, 1]
            )
        with self.assertRaises(worker.WorkerError) as raised:
            adapter.audit(None, 99)
        self.assertEqual(raised.exception.code, "adapter_error")
        self.assertNotIn("private-audit-diagnostic", str(raised.exception))

    def test_process_bounds_and_worker_error_categories(self):
        adapter = self.adapter()
        adapter.policy["timeoutSeconds"] = 1
        start = time.monotonic()
        with self.assertRaises(worker.WorkerError) as raised:
            adapter.evaluate({"slow": True})
        self.assertEqual(raised.exception.code, "worker_timeout")
        self.assertTrue(raised.exception.retryable)
        self.assertLess(time.monotonic() - start, 4)
        adapter.policy["timeoutSeconds"] = 5
        for key, code, retryable in (
            ("crash", "worker_crashed", True),
            ("large", "worker_limit", False),
            ("error", "adapter_error", False),
        ):
            with self.subTest(key=key), self.assertRaises(worker.WorkerError) as raised:
                adapter.evaluate({key: True})
            self.assertEqual(raised.exception.code, code)
            self.assertEqual(raised.exception.retryable, retryable)
        self.assertEqual(
            adapter.failure_guidance(
                worker.WorkerError("adapter_error", "offline witness"), {}, {}
            ),
            {"witness": "offline witness"},
        )

    def test_worker_identity_and_fail_closed_backend(self):
        policy = {"mode": "process", "timeoutSeconds": 3}
        identity = worker.worker_identity(policy)
        self.assertEqual(identity["backend"], "process")
        self.assertEqual(len(identity["implementation"]["entry"]), 64)
        with self.assertRaisesRegex(worker.WorkerError, "adapter_trust_required"):
            worker.WorkerAdapter(self.project, trust_plugin=False, policy=policy)
        with self.assertRaisesRegex(worker.WorkerError, "worker_policy_invalid"):
            worker.worker_identity({**policy, "timeoutSeconds": True})
        with patch.object(worker.sys, "platform", "unsupported"):
            with self.assertRaisesRegex(worker.WorkerError, "sandbox_unavailable"):
                self.adapter("sandbox")

    def test_sandbox_staging_excludes_holdout_and_rejects_hardlink_alias(self):
        config = self.config
        config["assets"]["dependencies"] = ["alias.txt"]
        alias = self.manifest.parent / "alias.txt"
        os.link(self.project.paths["holdout"], alias)
        self.manifest.write_text(json.dumps(config))
        self.project = Project.load(self.manifest)
        prepared = worker._SandboxProject(self.project, (), ())
        with self.assertRaisesRegex(worker.WorkerError, "sandbox_holdout_alias"):
            prepared.stage(self.folder / "rejected", False)
        config["assets"].pop("dependencies")
        self.manifest.write_text(json.dumps(config))
        self.project = Project.load(self.manifest)
        prepared = worker._SandboxProject(self.project, (), ())
        with self.assertRaisesRegex(worker.WorkerError, "sandbox_path_overlap"):
            worker._SandboxProject(
                self.project, (self.private,), (self.private.parent,)
            )
        development = self.folder / "dev-stage"
        audit = self.folder / "audit-stage"
        prepared.stage(development, False)
        prepared.stage(audit, True)
        self.assertFalse((development / "holdout.txt").exists())
        self.assertEqual((audit / "holdout.txt").read_text(), "holdout")

    def test_sandbox_stage_checks_bytes_against_parent_snapshot_without_rescan(self):
        self.project.frozen()
        with patch.object(
            self.project, "frozen", side_effect=AssertionError("repeat source scan")
        ):
            staged = worker._SandboxProject(self.project, (), ())
        (self.project.paths["development"]).write_text(
            "different-but-safe-fixture-data"
        )
        with self.assertRaises(worker.WorkerSourceChanged) as changed:
            staged.stage(self.folder / "changed-stage", False)
        self.assertEqual(changed.exception.code, "sandbox_source_changed")
        self.assertFalse(changed.exception.retryable)
        self.project.paths["development"].write_text("development")
        self.project.paths["holdout"].write_text("different-audit-fixture-data")
        staged.stage(self.folder / "development-stage", False)
        with self.assertRaises(worker.WorkerSourceChanged):
            staged.stage(self.folder / "independent-stage", True)

    def test_native_sandbox_denies_private_files_and_host_network(self):
        import socket

        try:
            adapter = self.adapter("sandbox")
        except worker.WorkerError as error:
            if error.code == "sandbox_unavailable" and not os.environ.get(
                "ISPOPT_TEST_REQUIRE_SANDBOX"
            ):
                self.skipTest("host does not allow the OS application sandbox")
            raise
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            listener.listen()
            diagnostics = adapter.evaluate(
                {
                    "private": str(self.private),
                    "check_network": listener.getsockname()[1],
                }
            )["diagnostics"]
        self.assertFalse(diagnostics["private_present"])
        self.assertFalse(diagnostics["holdout_present"])
        self.assertTrue(diagnostics["host_network_blocked"])
        self.assertEqual(
            adapter.audit(None, 77), [{"seed_seen": 77, "holdout_seen": True}, 1]
        )
