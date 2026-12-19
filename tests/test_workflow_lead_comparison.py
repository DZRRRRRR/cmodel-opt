"""Deliver a complete paired lead-research comparison using fixed software fixtures."""

from copy import deepcopy
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from ispopt.workflow.autonomous import preview_identity
from ispopt.workflow.project import Project, STRATEGY_SOURCES, strategy_hash
from scripts import lead_demo as demo


DIRECT = "direct-01"
SYSTEM = "system-01"


def create_fixture(root, *, version=1, contract=False):
    project, env = demo.create_fixture(root)
    config = demo.read_json(project)
    config["mode"] = "comparison"
    config["leadResearch"]["version"] = version
    project.write_text(json.dumps(config), encoding="utf-8")
    if contract:
        (root / "structure-contract").touch()
    for role, key in demo.ROLE_ENV.items():
        env[key] = json.dumps(
            [
                sys.executable,
                "-c",
                "import runpy,sys; runpy.run_path(sys.argv[1],run_name='__main__')",
                str(Path(__file__).resolve()),
                role,
                str(root),
            ]
        )
    return project, env


def run_fixture(root, *, version=1, contract=False):
    """Run in an empty directory and return reusable paths and verified software results."""
    project, env = create_fixture(root, version=version, contract=contract)
    card = demo.prepare(root, project, env)
    result = demo.cli(env, "auto", root / "run")
    return {
        "project": project,
        "env": env,
        "card": card,
        "run": root / "run",
        "delivery": root / "run-delivery",
        "result": result,
        "verification": demo.verify(root, env, result),
    }


def provider(role, root):
    request = json.load(sys.stdin)
    with (root / "calls.jsonl").open("a", encoding="utf-8") as log:
        log.write(json.dumps({"role": role, "request": request}) + "\n")
    if role == "engineering" and "leadResearch" not in request["context"]:
        response = demo._candidate_response(1)
    else:
        response = demo.fixture_response(root, role, request)
    if response.get("action") == "handoff" and (root / "structure-contract").exists():
        response["contract"] = {
            "family": "arithmetic",
            "expect": [{"node": "point", "change": "body"}],
        }
    if (
        role == "lead"
        and request["context"]["lab"]["nextId"] == "r2a1"
        and (root / "structure-contract").exists()
    ):
        (feedback,) = request["context"]["lab"]["engineering"]
        assert feedback["attribution"]["verdict"] == "consistent"
        assert feedback["attribution"]["diagnosis"] == "forecast_missed"
    json.dump(response, sys.stdout)


class LeadComparisonTests(unittest.TestCase):
    def test_paired_delivery_keeps_research_on_the_system_arm(self):
        with TemporaryDirectory(prefix="lead-comparison-") as location:
            root = Path(location).resolve()
            fixture = run_fixture(root)
            self.check_comparison(root, fixture)

    def test_version_two_feeds_contract_attribution_to_next_research_round(self):
        with TemporaryDirectory(prefix="lead-comparison-contract-") as location:
            root = Path(location).resolve()
            fixture = run_fixture(root, version=2, contract=True)
            self.check_comparison(root, fixture)
            env, run = fixture["env"], fixture["run"]
            reports = demo.cli(env, "study", run, "--group", SYSTEM, "--private")[
                "groups"
            ][SYSTEM]["leadResearch"]
            first, second = (turn["engineering"][0]["attribution"] for turn in reports)
            self.assertEqual(
                [first["verdict"], second["verdict"]], ["consistent", "consistent"]
            )
            self.assertEqual(first["diagnosis"], "forecast_missed")
            self.assertEqual(second["diagnosis"], "gain_unisolated")
            self.assertEqual(first["scope"], "development_edits_and_local_outputs_only")
            sent = next(
                call["request"]
                for call in demo.calls(root)
                if call["role"] == "lead"
                and call["request"]["context"]["lab"]["nextId"] == "r2a1"
            )
            self.assertEqual(
                sent["context"]["lab"]["engineering"][0]["attribution"], first
            )

    def check_comparison(self, root, fixture):
        env, run, delivery = (fixture[key] for key in ("env", "run", "delivery"))
        card, verification = fixture["card"], fixture["verification"]
        self.assertEqual(card["mode"], "comparison")
        self.assertEqual([g["id"] for g in card["groups"]], [DIRECT, SYSTEM])
        self.assertEqual(verification["comparison"], "complete")
        self.assertEqual(
            {g["id"]: g["effective_cost"] for g in verification["groups"]},
            {DIRECT: 84, SYSTEM: 62},
        )
        calls = demo.calls(root)
        engineering = [
            call["request"] for call in calls if call["role"] == "engineering"
        ]
        self.assertEqual(len(engineering), 4)
        for number, (direct, system) in enumerate(
            zip(engineering[::2], engineering[1::2]), 1
        ):
            self.assertEqual(direct["context"]["round"], number)
            self.assertEqual(system["context"]["round"], number)
            self.assertEqual(direct["slots"], system["slots"])
            self.assertNotIn("phase", direct)
            self.assertEqual(direct["plan"], {})
            self.assertIn("leadResearch", system["context"])
            direct_text = json.dumps(direct)
            for private in (
                demo.PRIVATE_MARKER,
                demo.BRIEF,
                '"leadResearch"',
                '"lab"',
                '"engineering"',
                '"inquiry"',
            ):
                self.assertNotIn(private, direct_text)

        public = demo.cli(env, "study", run)["groups"]
        private = demo.cli(env, "study", run, "--private")["groups"]
        direct_report = demo.cli(env, "study", run, "--private", "--group", DIRECT)
        self.assertEqual(direct_report["groups"], {})
        self.assertEqual(set(public), {SYSTEM})
        self.assertEqual(set(private), {SYSTEM})
        self.assertIn(demo.PRIVATE_MARKER, json.dumps(private))
        self.assertNotIn(demo.PRIVATE_MARKER, json.dumps(public))
        self.assertEqual(
            [
                row["verdict"]
                for turn in private[SYSTEM]["leadResearch"]
                for row in turn["engineering"]
            ],
            ["missed", "met"],
        )
        self.assertFalse(list((run / "groups" / DIRECT).glob("lead-*.json")))
        direct_replay = demo.cli(env, "replay", run, "--group", DIRECT)
        system_replay = demo.cli(env, "replay", run, "--group", SYSTEM)
        self.assertTrue(
            all(
                "leadResearch" not in row["historical"]
                for row in direct_replay["rounds"]
            )
        )
        self.assertTrue(
            all("leadResearch" in row["historical"] for row in system_replay["rounds"])
        )

        nodes = demo.read_json(delivery / "nodes.json")
        try:
            from jsonschema import Draft202012Validator
        except ImportError:
            pass
        else:
            schema = demo.read_json(demo.ROOT / "docs/contracts/nodes-v1.schema.json")
            Draft202012Validator(schema).validate(nodes)
        trace = nodes["trace"]
        self.assertEqual(
            trace["leadResearch"], {SYSTEM: public[SYSTEM]["leadResearch"]}
        )
        research_nodes = [node for node in nodes["nodes"] if "/lead/" in node["nodeId"]]
        self.assertTrue(all(node["group"] == SYSTEM for node in research_nodes))
        self.assertEqual(
            len(research_nodes), sum(call["role"] != "engineering" for call in calls)
        )
        self.assertEqual([call["group"] for call in trace["calls"]].count(DIRECT), 2)
        self.assertEqual([call["group"] for call in trace["calls"]].count(SYSTEM), 2)
        for file in delivery.iterdir():
            self.assertNotIn(demo.PRIVATE_MARKER.encode(), file.read_bytes())
        self.assertEqual(demo.cli(env, "auto", run), fixture["result"])
        self.assertEqual(demo.calls(root), calls)
        journal = run / "autonomy.json"
        original_journal = journal.read_bytes()
        forged = json.loads(original_journal)
        direct_dispatch = next(
            event
            for event in forged["events"]
            if event["kind"] == "provider_attempt" and event["group"] == DIRECT
        )
        direct_dispatch["plan"]["leadResearch"] = {"selected": ["r1a2"]}
        journal.write_text(json.dumps(forged), encoding="utf-8")
        blocked = demo.cli(env, "auto", run, returncode=2)
        self.assertEqual(blocked["reason"], "lead_research_changed")
        self.assertEqual(demo.calls(root), calls)
        journal.write_bytes(original_journal)
        specs = {
            "version": 1,
            "candidate": {
                "strategyHash": card["identity"]["strategyHash"],
                "providerFingerprint": card["provider"]["fingerprint"],
                "deliveries": [
                    {
                        "path": delivery.name,
                        "sha256": fixture["result"]["sha256sums_sha256"],
                    }
                ],
            },
            "fallback": {
                "strategyHash": "f" * 64,
                "providerFingerprint": card["provider"]["fingerprint"],
                "deliveries": [],
            },
        }
        matrix = root / "promotion.json"
        matrix.write_text(json.dumps(specs), encoding="utf-8")
        promotion = demo.cli(env, "promote", matrix, returncode=1)
        self.assertEqual(promotion["decision"], "blocked")
        self.assertEqual(
            promotion["candidate"]["invalid_evidence"][0]["reason"],
            "requires_v2_complete_exploration_comparison",
        )

    def test_strategy_policy_identity_ignores_module_and_local_root(self):
        with TemporaryDirectory(prefix="lead-comparison-id-") as location:
            folder = Path(location).resolve()
            cards = []
            for number in range(2):
                root = folder / str(number)
                root.mkdir()
                path, env = create_fixture(root)
                config = demo.read_json(path)
                config["leadResearch"]["brief"] += f" Fixture module {number}."
                path.write_text(json.dumps(config), encoding="utf-8")
                (path.parent / "iq.txt").write_text(
                    f"Fixture module {number} IQ", encoding="utf-8"
                )
                with patch.dict("os.environ", env, clear=True):
                    preview = preview_identity(Project.load(path), "local")
                self.assertFalse((root / "calls.jsonl").exists())
                self.assertFalse((root / "run").exists())
                card = demo.prepare(root, path, env)
                self.assertEqual(
                    preview,
                    {
                        "strategyHash": card["identity"]["strategyHash"],
                        "providerFingerprint": card["provider"]["fingerprint"],
                    },
                )
                cards.append(card)
                sources = Project.load(path).frozen()
                sources.update(
                    {
                        key: demo.read_json(root / "run/autonomy.json")["runtime"][key]
                        for key in STRATEGY_SOURCES
                    }
                )
                sources.update(
                    {
                        f"research-provider:{role}": value["strategyFingerprint"]
                        for role, value in card["leadResearch"]["providers"].items()
                    }
                )
                self.assertEqual(
                    strategy_hash(config, sources), card["identity"]["strategyHash"]
                )
                other = deepcopy(config)
                other["leadResearch"]["maxActionsPerRound"] = 7
                self.assertNotEqual(
                    strategy_hash(other, sources), card["identity"]["strategyHash"]
                )
                changed_sources = {**sources, "research-provider:lead": "d" * 64}
                self.assertNotEqual(
                    strategy_hash(config, changed_sources),
                    card["identity"]["strategyHash"],
                )
                version_two = deepcopy(config)
                version_two["leadResearch"].update(version=2, policy="adaptive")
                default = deepcopy(version_two)
                del default["leadResearch"]["policy"]
                self.assertEqual(
                    strategy_hash(version_two, sources), strategy_hash(default, sources)
                )
                version_two["leadResearch"]["policy"] = "cost_first"
                self.assertNotEqual(
                    strategy_hash(version_two, sources), strategy_hash(default, sources)
                )
                version_two["leadResearch"]["library"] = {
                    "path": "first.json",
                    "sha256": "a" * 64,
                }
                first_library = strategy_hash(version_two, sources)
                version_two["leadResearch"]["library"]["path"] = "second.json"
                self.assertEqual(strategy_hash(version_two, sources), first_library)
                version_two["leadResearch"]["library"]["sha256"] = "c" * 64
                self.assertNotEqual(strategy_hash(version_two, sources), first_library)
            first, second = cards
            self.assertNotEqual(first["protocolHash"], second["protocolHash"])
            self.assertNotEqual(
                first["leadResearch"]["briefHash"], second["leadResearch"]["briefHash"]
            )
            self.assertNotEqual(
                first["leadResearch"]["providers"]["lead"]["fingerprint"],
                second["leadResearch"]["providers"]["lead"]["fingerprint"],
            )
            self.assertEqual(
                first["identity"]["strategyHash"], second["identity"]["strategyHash"]
            )


if __name__ == "__main__":
    if len(sys.argv) == 4:
        provider(sys.argv[2], Path(sys.argv[3]))
    else:
        unittest.main()
