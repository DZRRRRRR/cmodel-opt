"""Exercise lead-driven research through the managed CLI with offline fixtures."""

from html import unescape
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import unittest

from scripts import lead_demo as demo


class LeadDeliveryTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory(prefix="lead-delivery-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.run_dir = self.root / "run"
        self.delivery = self.root / "run-delivery"
        self.project, self.env = demo.create_fixture(self.root)

    def prepare_fixture(self):
        card = demo.prepare(self.root, self.project, self.env)
        self.assertFalse((self.root / "calls.jsonl").exists())
        return card

    def auto(self, returncode=0):
        return demo.cli(self.env, "auto", self.run_dir, returncode=returncode)

    def study(self, *args):
        result = demo.cli(self.env, "study", self.run_dir, *args)
        return result["groups"][demo.GROUP]["leadResearch"]

    def test_open_first_test_repair_review_handoff_and_engineering_feedback(self):
        card = self.prepare_fixture()
        self.assertEqual(card["leadResearch"]["maxActionsPerRound"], 6)
        self.assertNotIn(demo.BRIEF, json.dumps(card))
        result = self.auto()
        (checked_group,) = demo.verify(self.root, self.env, result)["groups"]
        self.assertEqual(checked_group["acceptance"], "passed")
        self.assertEqual(checked_group["effective_cost"], 62)

        calls = demo.calls(self.root)
        self.assertEqual(
            [call["role"] for call in calls],
            [
                "lead",
                "lead",
                "lead",
                "reviewer",
                "lead",
                "engineering",
                "lead",
                "lead",
                "lead",
                "reviewer",
                "lead",
                "engineering",
            ],
        )
        (
            first,
            second,
            _,
            critique,
            _,
            make_first,
            next_round,
            correction,
            _,
            _,
            _,
            make_second,
        ) = (call["request"] for call in calls)
        self.assertEqual(first["phase"], "lead")
        self.assertEqual(first["context"]["lab"]["history"], [])
        (failed,) = second["context"]["lab"]["history"]
        self.assertEqual(failed["proposal"]["action"], "test")
        self.assertEqual(failed["evidence"]["status"], "counterexample")
        loss = failed["evidence"]["representation"]
        self.assertEqual(loss["status"], "information_loss")
        self.assertEqual(loss["minimum_worst_error"], 1)
        for side in ("left", "right"):
            xy = loss["witness"][side]["inputs"]
            self.assertEqual(loss["witness"]["signals"], [xy["y"] - xy["x"]])
        self.assertNotEqual(
            loss["witness"]["left"]["reference"], loss["witness"]["right"]["reference"]
        )
        self.assertEqual(critique["phase"], "critique")
        repair = critique["context"]["lab"]["history"][1]
        self.assertEqual(repair["proposal"]["parents"], ["r1a1"])
        self.assertEqual(repair["evidence"]["status"], "supported")
        self.assertEqual(repair["evidence"]["representation"]["minimum_worst_error"], 0)

        for request, selected in ((make_first, "r1a2"), (make_second, "r2a2")):
            self.assertNotIn("phase", request)
            self.assertEqual(request["slots"], 1)
            self.assertEqual(request["context"]["leadResearch"]["selected"], [selected])
            self.assertEqual(request["plan"]["leadResearch"]["selected"], [selected])
            (finding,) = request["context"]["leadResearch"]["findings"]
            self.assertEqual(finding["id"], selected)
        for request, bound in ((make_first, -20), (make_second, -30)):
            self.assertEqual(
                request["context"]["leadResearch"]["conclusion"]["forecast"],
                {"metric": "total_delta", "at_most": bound},
            )

        prior = next_round["context"]["lab"]["history"]
        self.assertEqual([row["id"] for row in prior], [f"r1a{i}" for i in range(1, 6)])
        self.assertEqual(prior[3]["role"], "reviewer")
        self.assertEqual(prior[3]["proposal"]["verdict"], "endorse")
        (development,) = next_round["context"]["development"]["history"]
        self.assertEqual(development["evaluation"]["cost"], 84)
        self.assertEqual(
            next_round["context"]["lab"]["engineering"],
            [
                {
                    "handoff": "r1a5",
                    "selected": ["r1a2"],
                    "candidate": "c001",
                    "parent": "original",
                    "category": "exact",
                    "forecast": {"metric": "total_delta", "at_most": -20},
                    "actual": -16,
                    "verdict": "missed",
                }
            ],
        )
        supported = make_second["context"]["leadResearch"]["findings"][0]
        failed_program = correction["context"]["lab"]["history"][-1]
        self.assertEqual(failed_program["proposal"]["parents"], ["r1a2", "r1a4"])
        self.assertEqual(failed_program["evidence"]["status"], "counterexample")
        self.assertEqual(failed_program["evidence"]["source"], "source_exhaustive")
        self.assertEqual(supported["proposal"]["parents"], ["r2a1"])
        self.assertEqual(supported["proposal"]["action"], "program")
        self.assertEqual(supported["evidence"]["checked"], 4096)
        comparison = supported["evidence"]["comparison"]
        self.assertEqual(
            comparison["fixed"], failed_program["evidence"]["violating_rows"]
        )
        self.assertEqual(comparison["fixed"], 1474)
        self.assertEqual(comparison["both_pass"], 2622)
        self.assertEqual(comparison["regressed"], 0)
        self.assertEqual(comparison["still_failing"], 0)
        transcript = json.dumps(calls)
        for secret in (str(self.root), "LEAD_SYNTHETIC_AUDIT", "holdout_commitment"):
            self.assertNotIn(secret, transcript)

        public = self.study()
        self.assertEqual([turn["stop"] for turn in public], ["handoff", "handoff"])
        self.assertEqual([turn["selected"] for turn in public], [["r1a2"], ["r2a2"]])
        self.assertNotIn("records", public[0])
        self.assertTrue(all("engineering" not in turn for turn in public))
        for secret in (demo.PRIVATE_MARKER, '"witness"', '"bindings"'):
            self.assertNotIn(secret, json.dumps(public))
        private = self.study("--private")
        self.assertEqual(private[0]["records"][0], failed)
        self.assertIn(demo.PRIVATE_MARKER, json.dumps(private))
        self.assertEqual(
            private[0]["engineering"], next_round["context"]["lab"]["engineering"]
        )
        (last_reading,) = private[1]["engineering"]
        self.assertEqual(last_reading["candidate"], "c002")
        self.assertEqual(last_reading["parent"], "original")
        self.assertEqual(last_reading["actual"], -38)
        self.assertEqual(last_reading["verdict"], "met")

        nodes = demo.read_json(self.delivery / "nodes.json")
        studio = demo.read_json(self.delivery / "studio.json")["cases"][0]
        self.assertEqual(nodes["trace"]["leadResearch"][demo.GROUP], public)
        self.assertEqual(studio["autonomy"]["leadResearch"][demo.GROUP], public)
        self.assertEqual(len(nodes["trace"]["slots"]), 2)
        self.check_published_schemas(nodes)
        for file in (self.run_dir / "autonomy.json", *self.delivery.iterdir()):
            if file.is_file():
                self.assertNotIn(
                    demo.PRIVATE_MARKER.encode(), file.read_bytes(), file.name
                )

        study_args = ("study", self.run_dir, "--format", "markdown")
        public_markdown = demo.cli(self.env, *study_args, output_json=False)
        private_markdown = demo.cli(
            self.env, *study_args, "--private", output_json=False
        )
        for content in (public_markdown, private_markdown):
            self.assertIn("r1a2", content)
            self.assertIn("r2a1", content)
            self.assertNotIn("LEAD_SYNTHETIC_AUDIT", content)
        self.assertIn(demo.PRIVATE_MARKER, unescape(private_markdown))
        self.assertIn("信号碰撞反例", private_markdown)
        self.assertIn("程序反例", private_markdown)
        self.assertIn("新增超差 0", private_markdown)
        self.assertIn("result -= 1", private_markdown)
        self.assertNotIn("result -= 1", public_markdown)
        self.assertNotIn("result -= 1", json.dumps(studio))
        self.assertNotIn("outputDigest", json.dumps(nodes))
        self.assertIn("total_delta` -16 · 未达预期", unescape(private_markdown))
        self.assertIn("total_delta` -38 · 达到预期", unescape(private_markdown))
        self.assertNotIn(demo.PRIVATE_MARKER, unescape(public_markdown))
        self.assertNotIn("信号碰撞反例", public_markdown)

        replay = demo.cli(self.env, "replay", self.run_dir)
        for row, report in zip(replay["rounds"], public, strict=True):
            self.assertEqual(row["historical"]["leadResearch"], report)
        replay_markdown = demo.cli(
            self.env, "replay", self.run_dir, "--format", "markdown", output_json=False
        )
        self.assertIn("r1a2", replay_markdown)
        self.assertIn("r2a2", replay_markdown)
        for content in (json.dumps(replay), unescape(replay_markdown)):
            for secret in (
                demo.PRIVATE_MARKER,
                "LEAD_SYNTHETIC_AUDIT",
                '"witness"',
                '"bindings"',
            ):
                self.assertNotIn(secret, content)

        report = demo.render(self.root, self.env, {"groups": [checked_group]})
        self.assertIn("100 → 84 → 62", report)
        self.assertIn("至少下降 20，候选 c001 实际下降 16，未达预期", report)
        self.assertIn("预计至少下降 30，实际下降 38", report)
        self.assertIn('href="#r1a4"', report)
        self.assertIn(f"修复 {comparison['fixed']} 处，新增 0 处", report)
        self.assertNotIn(demo.PRIVATE_MARKER, report)
        studio_html = (self.delivery / "studio.html").read_text(encoding="utf-8")
        self.assertEqual(demo.annotate_studio(studio_html).count(demo.STUDIO_NOTICE), 1)
        self.assertNotIn(demo.STUDIO_NOTICE, studio_html)
        self.assertEqual(self.auto(), result)
        self.assertEqual(demo.calls(self.root), calls)

        group_dir = self.run_dir / "groups" / demo.GROUP
        ledger_path = group_dir / "state.json"
        unchanged = ledger_path.read_bytes()
        ledger = json.loads(unchanged)
        final_attempt = next(row for row in ledger["attempts"] if row["id"] == "c002")
        final_attempt["evaluation"]["cost"] = 70
        ledger_path.write_text(json.dumps(ledger), encoding="utf-8")
        broken = demo.cli(self.env, "study", self.run_dir, "--private", returncode=2)
        self.assertEqual(broken["error"], "lead_research_changed")
        ledger_path.write_bytes(unchanged)

        private_path = group_dir / "lead-01-01.json"
        private_path.write_text('{"tampered":true}', encoding="utf-8")
        self.assertEqual(self.auto(returncode=2)["reason"], "lead_research_changed")
        self.assertEqual(demo.calls(self.root), calls)
        demo.verify(self.root, self.env, result)

    def check_published_schemas(self, nodes):
        try:
            from jsonschema import Draft202012Validator
        except ImportError:
            return
        schemas = demo.ROOT / "docs/contracts"
        for filename, artifact in (
            ("nodes-v1.schema.json", nodes),
            (
                "delivery-v2.schema.json",
                demo.read_json(self.delivery / "delivery.json"),
            ),
        ):
            schema = demo.read_json(schemas / filename)
            Draft202012Validator.check_schema(schema)
            Draft202012Validator(schema).validate(artifact)

    def test_abstention_does_not_dispatch_engineering(self):
        self.prepare_fixture()
        (self.root / "abstain").touch()
        blocked = self.auto(returncode=2)
        self.assertEqual(blocked["reason"], "research_inconclusive")
        self.assertEqual([call["role"] for call in demo.calls(self.root)], ["lead"])
        self.assertFalse(self.delivery.exists())

    def test_invalid_handoff_cannot_use_refuted_test_or_dispatch_engineering(self):
        self.prepare_fixture()
        (self.root / "invalid-handoff").touch()
        blocked = self.auto(returncode=2)
        self.assertEqual(blocked["reason"], "research_inconclusive")
        calls = demo.calls(self.root)
        self.assertEqual([call["role"] for call in calls], ["lead", "lead"])
        self.assertFalse(self.delivery.exists())
        self.assertEqual(self.auto(returncode=2), blocked)
        self.assertEqual(demo.calls(self.root), calls)

    def test_prepare_freezes_each_research_provider_identity(self):
        self.prepare_fixture()
        for role in ("lead", "reviewer"):
            with self.subTest(role=role):
                key = demo.ROLE_ENV[role]
                changed = {
                    **self.env,
                    key: json.dumps(json.loads(self.env[key]) + ["changed"]),
                }
                blocked = demo.cli(changed, "auto", self.run_dir, returncode=2)
                self.assertEqual(blocked["reason"], "provider_changed")
                self.assertFalse((self.root / "calls.jsonl").exists())

    def test_http_research_roles_keep_models_and_credentials_separate(self):
        config = demo.read_json(self.project)
        root = self.root
        posted = []
        roles = ("lead", "reviewer")
        models = {role: f"fixture-{role}-model" for role in roles}
        keys = {role: f"offline-fake-{role}-credential" for role in roles}

        class Gateway(BaseHTTPRequestHandler):
            def log_message(self, _format, *_args):
                pass

            def do_POST(self):
                role = self.path.removeprefix("/")
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                posted.append((role, body, self.headers.get("Authorization")))
                request = json.loads(body["messages"][-1]["content"])
                answer = demo.fixture_response(root, role, request)
                response = json.dumps(
                    {
                        "choices": [{"message": {"content": json.dumps(answer)}}],
                    }
                ).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(response)))
                self.end_headers()
                self.wfile.write(response)

        with HTTPServer(("127.0.0.1", 0), Gateway) as server:
            url = f"http://127.0.0.1:{server.server_port}"
            for role in roles:
                config["leadResearch"][role] = "openai-compatible"
                prefix = f"ISPOPT_{role.upper()}_OPENAI_"
                self.env[prefix + "URL"] = f"{url}/{role}"
                self.env[prefix + "MODEL"] = models[role]
                self.env[prefix + "API_KEY"] = keys[role]
            self.project.write_text(json.dumps(config), encoding="utf-8")
            listener = Thread(target=server.serve_forever, daemon=True)
            listener.start()
            try:
                card = self.prepare_fixture()
                self.assertEqual(posted, [])
                demo.verify(self.root, self.env, self.auto())
            finally:
                server.shutdown()
                listener.join()

        identities = card["leadResearch"]["providers"]
        self.assertEqual(
            {identity["kind"] for identity in identities.values()},
            {"openai-compatible"},
        )
        self.assertNotEqual(
            identities["lead"]["fingerprint"], identities["reviewer"]["fingerprint"]
        )
        self.assertEqual(
            [role for role, _, _ in posted],
            [
                "lead",
                "lead",
                "lead",
                "reviewer",
                "lead",
                "lead",
                "lead",
                "lead",
                "reviewer",
                "lead",
            ],
        )
        for role, body, auth in posted:
            self.assertEqual(body["model"], models[role])
            self.assertEqual(auth, f"Bearer {keys[role]}")
            serialized = json.dumps(body)
            for key in keys.values():
                self.assertNotIn(key, serialized)

        engineering_calls = demo.calls(self.root)
        self.assertEqual(
            [call["role"] for call in engineering_calls], ["engineering"] * 2
        )
        public_data = [
            json.dumps(engineering_calls).encode(),
            json.dumps(self.study()).encode(),
        ]
        public_data.extend(
            file.read_bytes()
            for file in (self.run_dir / "autonomy.json", *self.delivery.iterdir())
            if file.is_file()
        )
        for data in public_data:
            for secret in (url, *models.values(), *keys.values()):
                self.assertNotIn(secret.encode(), data)

    def test_reviewer_transport_failure_is_not_retried_or_dispatched(self):
        self.prepare_fixture()
        marker = self.root / "fail-reviewer"
        marker.touch()
        blocked = self.auto(returncode=2)
        self.assertEqual(blocked["reason"], "research_inconclusive")
        calls = demo.calls(self.root)
        self.assertEqual(
            [call["role"] for call in calls], ["lead", "lead", "lead", "reviewer"]
        )
        marker.unlink()
        self.assertEqual(self.auto(returncode=2), blocked)
        self.assertEqual(demo.calls(self.root), calls)
        self.assertFalse(self.delivery.exists())
        (public,) = self.study()
        self.assertEqual(public["stop"], "failed")
        self.assertEqual(public["steps"][-1]["status"], "transport_error")
        self.assertEqual(public["steps"][-1]["role"], "reviewer")


if __name__ == "__main__":
    unittest.main()
