"""Provider transport tests. No network or model calls are made."""

import io
import json
import os
import sys
import tempfile
import unittest
import urllib.error
import urllib.request
from unittest.mock import patch

from ispopt.explore import provider


REQUEST = {
    "context": {"original": "测试"},
    "plan": {"model_instructions": "Read the measured constraints."},
    "slots": [{"id": "c001"}],
    "response_schema": {"required": ["candidates"]},
}
PROPOSAL = {
    "candidates": [{"parent": "original", "hypothesis": "fixture", "edits": []}]
}
REMOTE_ENV = {
    "ISPOPT_OPENAI_URL": "https://models.example.invalid/v1/chat/completions",
    "ISPOPT_OPENAI_MODEL": "test-model",
    "ISPOPT_OPENAI_API_KEY": "test-key",
}


def local(code, *args, timeout="5"):
    return provider.get_provider(
        "local",
        env={
            "ISPOPT_PROVIDER_COMMAND": json.dumps([sys.executable, "-c", code, *args]),
            "ISPOPT_PROVIDER_TIMEOUT": timeout,
        },
    )


class ProviderCase(unittest.TestCase):
    def test_local_request_and_arguments(self):
        with tempfile.TemporaryDirectory() as directory:
            side_effect = os.path.join(directory, "marker")
            arg = "$(touch " + side_effect + ")"
            self.assertEqual(
                local(
                    "import sys,json; request=json.load(sys.stdin); "
                    "assert request['context']['original']=='测试'; "
                    "assert sys.argv[1].startswith('$(touch '); "
                    f"print({json.dumps(PROPOSAL)!r})",
                    arg,
                ).propose(REQUEST),
                PROPOSAL,
            )
            self.assertFalse(os.path.exists(side_effect))

    def test_local_passes_invalid_proposals_to_the_experiment(self):
        for content in (
            "not JSON",
            '{"candidates":[],"candidates":[]}',
            '{"candidates":[1e999]}',
            "[]",
        ):
            with self.subTest(content=content):
                self.assertEqual(
                    local(f"print({content!r})").propose(REQUEST),
                    (content + "\n").encode(),
                )

    def test_local_process_errors_leave_proposal_pending(self):
        with self.assertRaisesRegex(provider.ProviderError, "status 3"):
            local("import sys; sys.exit(3)").propose(REQUEST)
        with self.assertRaisesRegex(provider.ProviderError, "timed out"):
            local("import time; time.sleep(10)", timeout="0.1").propose(REQUEST)

    def test_payload_size_limit(self):
        with patch.object(provider, "MAX_JSON_BYTES", 512):
            with self.assertRaisesRegex(provider.ProviderError, "JSON exceeds"):
                local("print('x' * 4096)").propose(REQUEST)
            with self.assertRaisesRegex(provider.ProviderError, "request exceeds"):
                local("raise RuntimeError").propose({"context": "x" * 4096})

    def test_configuration_does_not_fallback_to_remote(self):
        for name, env in (
            ("unknown", REMOTE_ENV),
            ("local", {}),
            ("local", {"ISPOPT_PROVIDER_COMMAND": '"python3 -m client"'}),
            (
                "local",
                {
                    "ISPOPT_PROVIDER_COMMAND": '["python3"]',
                    "ISPOPT_PROVIDER_TIMEOUT": "nan",
                },
            ),
            ("openai-compatible", {}),
            (
                "openai-compatible",
                REMOTE_ENV | {"ISPOPT_OPENAI_URL": "http://models.example.invalid"},
            ),
            (
                "openai-compatible",
                REMOTE_ENV
                | {"ISPOPT_OPENAI_URL": "https://secret@models.example.invalid"},
            ),
        ):
            with (
                self.subTest(name=name, env_keys=sorted(env)),
                self.assertRaises(provider.ProviderError),
            ):
                provider.get_provider(name, env=env)

    def test_chat_request_and_json_response(self):
        adapter = provider.get_provider("openai-compatible", env=REMOTE_ENV)
        body = {"choices": [{"message": {"content": json.dumps(PROPOSAL)}}]}
        with patch.object(
            adapter.opener, "open", return_value=io.BytesIO(json.dumps(body).encode())
        ) as call:
            self.assertEqual(adapter.propose(REQUEST), PROPOSAL)
        req = call.call_args.args[0]
        payload = json.loads(req.data)
        self.assertEqual(req.get_method(), "POST")
        self.assertEqual(req.get_header("Authorization"), "Bearer test-key")
        self.assertEqual(payload["model"], "test-model")
        self.assertEqual(json.loads(payload["messages"][1]["content"]), REQUEST)
        self.assertIn(
            REQUEST["plan"]["model_instructions"], payload["messages"][0]["content"]
        )
        self.assertEqual(call.call_args.kwargs["timeout"], provider.DEFAULT_TIMEOUT)

    def test_chat_failed_status_and_redirects(self):
        adapter = provider.get_provider("openai-compatible", env=REMOTE_ENV)
        redirect_handler = next(
            h for h in adapter.opener.handlers if isinstance(h, provider._NoRedirect)
        )
        req = urllib.request.Request(REMOTE_ENV["ISPOPT_OPENAI_URL"])
        self.assertIsNone(
            redirect_handler.redirect_request(
                req, None, 302, "", {}, "https://other.invalid"
            )
        )
        exc = urllib.error.HTTPError(
            req.full_url, 302, "redirect", {}, io.BytesIO(b"private body")
        )
        with patch.object(adapter.opener, "open", side_effect=exc):
            with self.assertRaisesRegex(
                provider.ProviderError, r"^model endpoint returned HTTP 302$"
            ):
                adapter.propose(REQUEST)

    def test_chat_malformed_envelope_or_content(self):
        adapter = provider.get_provider("openai-compatible", env=REMOTE_ENV)
        for body, expected in (
            (b'{"choices":[]}', "no message content"),
            (b'{"choices":[{"message":{"content":null}}]}', "must be a JSON string"),
            (b"x" * (provider.MAX_JSON_BYTES + 1), "exceeds the size limit"),
        ):
            with (
                self.subTest(expected=expected),
                patch.object(adapter.opener, "open", return_value=io.BytesIO(body)),
                self.assertRaisesRegex(provider.ProviderError, expected),
            ):
                adapter.propose(REQUEST)

    def test_chat_preserves_unparseable_model_content(self):
        adapter = provider.get_provider("openai-compatible", env=REMOTE_ENV)
        body = b'{"choices":[{"message":{"content":"markdown"}}]}'
        with patch.object(adapter.opener, "open", return_value=io.BytesIO(body)):
            self.assertEqual(adapter.propose(REQUEST), "markdown")


if __name__ == "__main__":
    unittest.main()
