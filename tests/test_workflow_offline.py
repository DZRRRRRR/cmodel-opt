"""Test managed research egress policy using only offline software fixtures."""

from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path
import socket
import ssl
from tempfile import TemporaryDirectory
from threading import Thread
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from ispopt.explore.provider import (
    OfflineProviderError,
    ProviderError,
    _OfflineConnection,
    get_provider,
)
from ispopt.workflow.autonomous import Blocked, GuidedProvider
from scripts import lead_demo


ROLES = ("engineering", "lead", "reviewer")
FAKE_PUBLIC = "https://gateway.example.invalid/v1/chat/completions"
BLOCKED = "offline_provider_required"


def configuration(url, role="engineering"):
    prefix = "ISPOPT_" if role == "engineering" else f"ISPOPT_{role.upper()}_"
    return {
        prefix + "OPENAI_URL": url,
        prefix + "OPENAI_MODEL": f"offline-fixture-{role}",
        prefix + "OPENAI_API_KEY": f"synthetic-test-credential-{role}",
    }


class OfflineTransportTests(unittest.TestCase):
    def test_address_policy_is_literal_and_does_not_resolve_at_configuration(self):
        allowed = (
            "http://localhost:8181/v1/chat/completions",
            "https://127.0.0.1",
            "http://127.14.3.2/v1",
            "http://[::1]:8181/v1",
            "https://[::1]/v1",
            "https://10.1.2.3/v1",
            "https://172.31.2.3/v1",
            "https://192.168.10.100/v1",
            "https://[fd00:1::5]:8181/v1",
            "https://[fc00::15]/v1",
        )
        denied = (
            FAKE_PUBLIC,
            "https://localhost.example.invalid/v1",
            "https://localhost./v1",
            "https://198.51.100.20/v1",
            "https://[2001:db8::5]/v1",
            "https://100.64.0.1/v1",
            "https://169.254.169.254/v1",
            "https://172.32.1.2/v1",
            "https://0.0.0.0/v1",
            "https://[::]/v1",
            "https://[fe80::1%25eth0]/v1",
            "https://[::ffff:127.0.0.1]/v1",
            "http://10.1.2.3/v1",
            "http://[fd00::5]/v1",
            "https://127.000.0.1/v1",
            "https://127.1/v1",
            "https://2130706433/v1",
            "https://0x7f000001/v1",
            "https://127.0.0.1:/v1",
            "https://127.0.0.1:0/v1",
            "https://127.0.0.1:65536/v1",
            "https://[::1]trailing/v1",
            "https://localhost@10.0.0.1/v1",
            "https://10.0.0.1\\@localhost/v1",
            "https://10.0.0.1/%2f/v1",
            "https://10.0.0.1//v1",
            "https://10.0.0.1/../v1",
            "https://10.0.0.1/v1?",
            "https://10.0.0.1/v1#",
            " https://10.0.0.1/v1",
            "https://10.0.0.1/v1\n",
        )
        with patch("socket.getaddrinfo", side_effect=AssertionError("unexpected DNS")):
            for url in allowed:
                with self.subTest(url=url):
                    get_provider(
                        "openai-compatible", env=configuration(url), offline=True
                    )
            for url in denied:
                with self.subTest(url=url), self.assertRaises(OfflineProviderError):
                    get_provider(
                        "openai-compatible", env=configuration(url), offline=True
                    )
            # Established non-lead callers still accept configured HTTPS hostnames.
            self.assertEqual(
                get_provider("openai-compatible", env=configuration(FAKE_PUBLIC)).url,
                FAKE_PUBLIC,
            )

    def test_private_https_pins_the_literal_socket_and_keeps_tls_verification(self):
        provider = get_provider(
            "openai-compatible",
            env=configuration("https://[fd00:1::5]:8181/v1"),
            offline=True,
        )
        scheme, host, address, port, _ = provider.offline_endpoint
        connection = _OfflineConnection(scheme, host, address, port, provider.timeout)
        self.assertEqual(connection.tls.verify_mode, ssl.CERT_REQUIRED)
        self.assertTrue(connection.tls.check_hostname)
        with (
            patch("socket.getaddrinfo", side_effect=AssertionError("unexpected DNS")),
            patch("socket.socket") as create_socket,
            patch.object(connection.tls, "wrap_socket") as wrap,
        ):
            connection.connect()
        create_socket.assert_called_once_with(socket.AF_INET6, socket.SOCK_STREAM)
        create_socket.return_value.connect.assert_called_once_with(("fd00:1::5", 8181))
        wrap.assert_called_once_with(
            create_socket.return_value, server_hostname="fd00:1::5"
        )

    def test_loopback_is_direct_with_no_dns_proxy_or_redirect(self):
        paths = []

        class Gateway(BaseHTTPRequestHandler):
            def log_message(self, _format, *_args):
                pass

            def do_POST(self):
                paths.append(self.path)
                self.rfile.read(int(self.headers["Content-Length"]))
                if self.path == "/redirect":
                    self.send_response(307)
                    self.send_header(
                        "Location",
                        f"http://127.0.0.1:{self.server.server_port}/unexpected",
                    )
                    self.end_headers()
                    return
                response = (
                    b'{"choices":[{"message":{"content":"{\\"fixture\\": true}"}}]}'
                )
                self.send_response(200)
                self.send_header("Content-Length", str(len(response)))
                self.end_headers()
                self.wfile.write(response)

        with HTTPServer(("127.0.0.1", 0), Gateway) as server:
            listener = Thread(target=server.serve_forever, daemon=True)
            listener.start()
            try:
                url = f"http://localhost:{server.server_port}"
                with (
                    patch(
                        "socket.getaddrinfo",
                        side_effect=AssertionError("unexpected DNS"),
                    ),
                    patch(
                        "urllib.request.getproxies",
                        side_effect=AssertionError("unexpected proxy discovery"),
                    ),
                ):
                    direct = get_provider(
                        "openai-compatible",
                        env=configuration(f"{url}/direct"),
                        offline=True,
                    )
                    self.assertEqual(
                        direct.propose({"fixture": "offline"}), {"fixture": True}
                    )
                    redirect = get_provider(
                        "openai-compatible",
                        env=configuration(f"{url}/redirect"),
                        offline=True,
                    )
                    with self.assertRaisesRegex(ProviderError, "HTTP 307"):
                        redirect.propose({"fixture": "offline"})
            finally:
                server.shutdown()
                listener.join()
        self.assertEqual(paths, ["/direct", "/redirect"])


class ManagedOfflineTests(unittest.TestCase):
    def test_doctor_and_prepare_reject_each_role_before_loading_adapter(self):
        for role in ROLES:
            with (
                self.subTest(role=role),
                TemporaryDirectory(prefix="offline-prepare-") as folder,
            ):
                root = Path(folder)
                project, env = self.make_fixture(root)
                env.update(configuration(FAKE_PUBLIC, role))
                owner_modules = project.parent / "adapter.py"
                with owner_modules.open("a", encoding="utf-8") as adapter:
                    adapter.write(
                        '\nfrom pathlib import Path\nPath(__file__).with_name("adapter-imported").touch()\n'
                    )
                doctor = lead_demo.cli(
                    env,
                    "doctor",
                    project,
                    "--provider",
                    "openai-compatible",
                    returncode=2,
                )
                self.assertIn(BLOCKED, [entry["code"] for entry in doctor["blockers"]])
                self.assertNotIn(FAKE_PUBLIC, json.dumps(doctor))
                if role != "engineering":
                    doctor = lead_demo.cli(env, "doctor", project, returncode=2)
                    self.assertTrue(
                        any(
                            entry["code"] == BLOCKED and entry["role"] == role
                            for entry in doctor["blockers"]
                        )
                    )
                options = (
                    root / "run",
                    project,
                    "--provider",
                    "openai-compatible",
                    "--trust-local-adapter",
                )
                for command in ("prepare", "auto"):
                    result = lead_demo.cli(env, command, *options, returncode=2)
                    self.assertEqual(
                        result, {"execution": "blocked", "reason": BLOCKED}
                    )
                self.assertFalse(owner_modules.with_name("adapter-imported").exists())
                self.assertFalse((root / "calls.jsonl").exists())

    def test_resume_rejects_every_role_before_dispatch_and_exposes_safe_state(self):
        with TemporaryDirectory(prefix="offline-resume-") as folder:
            root = Path(folder)
            project, env = self.make_fixture(root)
            run = root / "run"
            lead_demo.cli(
                env,
                "prepare",
                run,
                project,
                "--provider",
                "openai-compatible",
                "--trust-local-adapter",
            )
            for role in ROLES:
                with self.subTest(role=role):
                    changed = {**env, **configuration(FAKE_PUBLIC, role)}
                    result = lead_demo.cli(changed, "auto", run, returncode=2)
                    self.assertEqual(
                        result, {"execution": "blocked", "reason": BLOCKED}
                    )
                    inspected = lead_demo.cli(env, "inspect", run)
                    self.assertIn(BLOCKED, json.dumps(inspected))
                    self.assertNotIn(FAKE_PUBLIC, json.dumps(inspected))
            self.assertFalse((root / "calls.jsonl").exists())

    def test_every_provider_is_revalidated_during_guided_dispatch(self):
        identity = {"kind": "openai-compatible", "fingerprint": "fake"}
        journal = SimpleNamespace(
            state={
                "provider": identity,
                "taskCard": {
                    "leadResearch": {
                        "providers": {role: identity for role in ("lead", "reviewer")}
                    }
                },
            }
        )
        wrapper = GuidedProvider(None, journal, "single-01", False)
        for role in ROLES:
            with (
                self.subTest(role=role),
                patch.dict("os.environ", configuration(FAKE_PUBLIC, role), clear=True),
                self.assertRaisesRegex(Blocked, BLOCKED),
            ):
                wrapper._fresh_provider(None if role == "engineering" else role)

    @staticmethod
    def make_fixture(root):
        project, env = lead_demo.create_fixture(root)
        config = lead_demo.read_json(project)
        for role in ROLES:
            env.update(configuration("http://127.0.0.1:1/v1", role))
            if role != "engineering":
                config["leadResearch"][role] = "openai-compatible"
        project.write_text(json.dumps(config), encoding="utf-8")
        return project, env


if __name__ == "__main__":
    unittest.main()
