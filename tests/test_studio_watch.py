"""Exercise the local read-only viewer with a small, changing workflow ledger."""

import http.client
import json
import os
import selectors
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

from ispopt.studio.watch import WatchServer


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    replacement = path.with_suffix(".new")
    replacement.write_text(json.dumps(value), encoding="utf-8")
    os.replace(replacement, path)


class StudioWatchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with socket.socket() as probe:
            try:
                probe.bind(("127.0.0.1", 0))
            except PermissionError as error:
                raise unittest.SkipTest(
                    "sandbox blocks local socket binding"
                ) from error

    def test_live_snapshots_preserve_privacy_across_workflow_phases(self):
        with tempfile.TemporaryDirectory() as folder:
            run = Path(folder) / "private-selected-run"
            with WatchServer(run) as server:
                thread = threading.Thread(target=server.serve_forever)
                thread.start()
                try:
                    self.exercise(server, run)
                finally:
                    server.shutdown()
                    thread.join(5)
                    self.assertFalse(thread.is_alive())

    def request(self, server, path="/snapshot.json", *, headers=None):
        connection = http.client.HTTPConnection(
            "127.0.0.1", server.server_port, timeout=5
        )
        try:
            connection.request("GET", path, headers=headers or {})
            response = connection.getresponse()
            return response.status, dict(response.getheaders()), response.read()
        finally:
            connection.close()

    def exercise(self, server, run):
        self.assertEqual(server.server_address[0], "127.0.0.1")
        page_status, headers, page = self.request(server, "/")
        self.assertEqual(page_status, 200)
        self.assertIn(b'"live":true', page)
        self.assertIn("frame-ancestors 'none'", headers["Content-Security-Policy"])
        status, _, data = self.request(server)
        self.assertEqual(status, 200)
        self.assertNotIn(b'"live"', data)
        self.assertEqual(json.loads(data)["defaultGroup"], "pending")
        self.assertFalse(run.exists())

        manifest_path = run / "experiment.json"
        state_path = run / "groups/single-01/state.json"
        secret = "PRIVATE_WORKFLOW_KEY"
        metadata = {
            "phase": "search",
            "task": "point-adapter",
            "groups": [{"id": "single-01"}],
        }
        baseline = {"graph": {"private": secret}, "evaluation": {"cost": 100}}
        ledger = {"baseline": baseline, "objective": {"audit_sample_unit": "samples"}}
        write(manifest_path, metadata)
        self.assertEqual(self.request(server)[0], 503)
        write(state_path, ledger)
        status, headers, initial = self.request(server)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(initial)["defaultGroup"], "single-01")
        self.assertEqual(json.loads(initial)["cases"][0]["groups"][0]["attempts"], [])
        tag = headers["ETag"]
        self.assertEqual(self.request(server, headers={"If-None-Match": tag})[0], 304)

        ledger["attempts"] = [
            {
                "id": "c001",
                "parent": "original",
                "round": 1,
                "slot": 1,
                "graph": {"private": secret},
                "category": "exact",
                "evaluation": {"cost": 70},
            },
            {"id": "c002", "round": 1, "slot": 2, "category": "reserved"},
        ]
        write(state_path, ledger)
        status, headers, partial = self.request(server, headers={"If-None-Match": tag})
        self.assertEqual(status, 200)
        self.assertNotEqual(headers["ETag"], tag)
        self.assertNotIn(secret.encode(), partial)
        self.assertNotIn(str(run).encode(), partial)
        self.assertEqual(
            [
                row["category"]
                for row in json.loads(partial)["cases"][0]["groups"][0]["attempts"]
            ],
            ["exact", "reserved"],
        )

        ledger["locked"] = {"id": "c001", "cost": 70}
        ledger["audit"] = {
            "locked": ledger["locked"],
            "status": "complete",
            "retained": "c001",
            "retained_cost": 70,
            "frame_pairs": 256,
            "seed": secret,
        }
        write(manifest_path, {**metadata, "phase": "auditing"})
        write(state_path, ledger)
        auditing = json.loads(self.request(server)[2])
        self.assertIsNone(auditing["cases"][0]["groups"][0]["audit"])
        self.assertFalse(auditing["complete"])

        write(manifest_path, {**metadata, "phase": "audited"})
        status, _, data = self.request(server)
        self.assertEqual(status, 200)
        final = json.loads(data)
        self.assertTrue(final["complete"])
        audit = final["cases"][0]["groups"][0]["audit"]
        self.assertEqual((audit["pairs"], audit["sampleUnit"]), (256, "个样本"))
        self.assertNotIn(secret.encode(), data)

        state_path.write_text('{"bad":' + secret, encoding="utf-8")
        status, _, unavailable = self.request(server)
        self.assertEqual(status, 503)
        self.assertNotIn(secret.encode(), unavailable)
        self.assertNotIn(str(run).encode(), unavailable)
        write(state_path, ledger)
        self.assertEqual(json.loads(self.request(server)[2]), final)

        for path in (
            "/experiment.json",
            "//snapshot.json",
            "/../snapshot.json",
            "/groups/",
            "/snapshot.json?file=secret",
        ):
            with self.subTest(path=path):
                self.assertEqual(self.request(server, path)[0], 404)
        self.assertEqual(
            self.request(server, headers={"Host": "rebound.example"})[0], 403
        )
        self.assertEqual(
            self.request(server, headers={"Origin": "https://elsewhere.example"})[0],
            403,
        )

        other = run.parent / "unrelated.json"
        write(other, ledger)
        state_path.unlink()
        state_path.symlink_to(other)
        self.assertEqual(self.request(server)[0], 503)

    def test_cli_prints_address_and_stops_on_interrupt(self):
        with tempfile.TemporaryDirectory() as folder:
            run = Path(folder) / "waiting"
            with subprocess.Popen(
                [sys.executable, "-m", "ispopt.studio.watch", str(run)],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            ) as process:
                try:
                    with selectors.DefaultSelector() as selector:
                        selector.register(process.stdout, selectors.EVENT_READ)
                        self.assertTrue(selector.select(5), "watch did not print a URL")
                    self.assertRegex(
                        process.stdout.readline(), r"^http://127\.0\.0\.1:[0-9]+/\n$"
                    )
                    process.send_signal(signal.SIGINT)
                    self.assertEqual(process.wait(timeout=5), 0)
                    self.assertEqual(process.stderr.read(), "")
                    self.assertFalse(run.exists())
                finally:
                    if process.poll() is None:
                        process.kill()
                        process.wait(timeout=5)
