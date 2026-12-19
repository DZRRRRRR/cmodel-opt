"""Pilot admission applies the restricted transport requirement to every model role."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from ispopt.workflow.assurance import readiness
from ispopt.workflow.autonomous import Blocked, _admit
from ispopt.workflow.lead_evidence import validate_policy
from scripts import lead_demo as demo
from test_workflow_lead_comparison import create_fixture
from test_workflow_promotion import profile, task_card


GATEWAY = "openai-compatible"


class PilotRoleTests(unittest.TestCase):
    def test_each_optional_or_required_model_role_is_checked(self):
        for engineering, lead, reviewer in (
            (GATEWAY, None, None),
            (GATEWAY, GATEWAY, None),
            (GATEWAY, GATEWAY, GATEWAY),
            (GATEWAY, "local", None),
            (GATEWAY, "local", GATEWAY),
            (GATEWAY, GATEWAY, "local"),
            (GATEWAY, "local", "local"),
            ("local", GATEWAY, GATEWAY),
        ):
            with self.subTest(engineering=engineering, lead=lead, reviewer=reviewer):
                card = task_card(profile("denoise"), "a" * 64, "sandbox")
                card["provider"]["kind"] = engineering
                if lead:
                    card["leadResearch"] = {
                        "version": 2,
                        "briefHash": "a" * 64,
                        "maxActionsPerRound": 6,
                        "developmentProbes": False,
                        "policy": "adaptive",
                        "providers": {
                            role: {
                                "kind": kind,
                                "fingerprint": "b" * 64,
                                "strategyFingerprint": "c" * 64,
                            }
                            for role, kind in (("lead", lead), ("reviewer", reviewer))
                            if kind
                        },
                    }
                    validate_policy(card["leadResearch"])
                result = readiness(card)
                missing = [
                    item["id"] for item in result["checks"] if not item["passed"]
                ]
                if "local" in (engineering, lead, reviewer):
                    self.assertEqual(missing, ["restricted_provider"])
                    with self.assertRaises(Blocked) as failure:
                        _admit(card)
                    self.assertEqual(failure.exception.missing, missing)
                    self.assertEqual(
                        failure.exception.unrestricted_roles,
                        [
                            role
                            for role, kind in zip(
                                ("engineering", "lead", "reviewer"),
                                (engineering, lead, reviewer),
                                strict=True,
                            )
                            if kind == "local"
                        ],
                    )
                else:
                    self.assertTrue(result["ready"], missing)
                    _admit(card)

    def test_local_smoke_still_delivers_but_has_no_pilot_ready_evidence(self):
        with TemporaryDirectory(prefix="pilot-role-smoke-") as folder:
            root = Path(folder).resolve()
            project, env = create_fixture(root, version=2, contract=True)
            run = root / "run"
            demo.prepare(root, project, env)
            denied = demo.cli(env, "auto", run, "--require-pilot", returncode=2)
            self.assertEqual(denied["reason"], "pilot_requirements_unmet")
            self.assertIn("restricted_provider", denied["missing"])
            self.assertEqual(
                denied["unrestricted_roles"], ["engineering", "lead", "reviewer"]
            )
            self.assertFalse((root / "calls.jsonl").exists())

            env_changed = env.copy()
            reviewer_env = demo.ROLE_ENV["reviewer"]
            command = json.loads(env[reviewer_env])
            original = Path(command[-3])
            changed = root / original.name
            changed.write_bytes(
                original.read_bytes() + b"\n# Changed provider dependency.\n"
            )
            command[-3] = str(changed)
            env_changed[reviewer_env] = json.dumps(command)
            denied = demo.cli(env_changed, "auto", run, returncode=2)
            self.assertEqual(denied["reason"], "provider_changed")
            self.assertFalse((root / "calls.jsonl").exists())

            result = demo.cli(env, "auto", run)
            checked = demo.verify(root, env, result)
            self.assertTrue(checked["passed"])
            self.assertFalse(checked["engineering_readiness"]["ready"])
            self.assertIn(
                "restricted_provider",
                checked["engineering_readiness"]["missing_checks"],
            )
            self.assertEqual(
                checked["engineering_readiness"]["unrestricted_roles"],
                ["engineering", "lead", "reviewer"],
            )
            denied = demo.cli(env, "auto", run, "--require-pilot", returncode=2)
            self.assertEqual(denied["reason"], "pilot_requirements_unmet")


if __name__ == "__main__":
    unittest.main()
