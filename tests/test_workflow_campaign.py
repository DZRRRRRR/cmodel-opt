"""Exercise authorized campaign orchestration using software-only fixture projects."""

from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from ispopt.workflow import campaign
from ispopt.workflow.project import digest
from scripts import lead_demo as demo
from test_workflow_lead_comparison import create_fixture


class CampaignTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory(prefix="lead-campaign-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.workspace = self.root / "work"
        candidate, self.env = create_fixture(self.root, version=2, contract=True)
        self.candidate = candidate
        self.fallback = candidate.with_name("fallback.json")
        config = demo.read_json(candidate)
        config["leadResearch"]["policy"] = "cost_first"
        self.fallback.write_text(json.dumps(config), encoding="utf-8")
        self.plan = self.root / "plan.json"
        self.plan.write_text(
            json.dumps(
                {
                    "version": 1,
                    "provider": "local",
                    "isolation": "process",
                    "evaluations": [
                        {
                            "candidate": str(candidate.relative_to(self.root)),
                            "fallback": str(self.fallback.relative_to(self.root)),
                        }
                    ],
                    "activation": "active.json",
                }
            ),
            encoding="utf-8",
        )

    def test_smoke_campaign_delivers_and_resumes_but_cannot_activate(self):
        args = (
            "evolve",
            "campaign",
            self.plan,
            self.workspace,
            "--trust-local-adapter",
        )
        result = demo.cli(self.env, *args, returncode=1)
        self.assertEqual(result["decision"], "blocked")
        self.assertIsNone(result["selected"])
        self.assertIsNone(result["activation"])
        matrix = self.workspace / "matrix.json"
        self.assertEqual(digest(matrix), result["matrixSha256"])
        specs = demo.read_json(matrix)
        self.assertNotEqual(
            specs["candidate"]["strategyHash"], specs["fallback"]["strategyHash"]
        )
        self.assertEqual(
            specs["candidate"]["providerFingerprint"],
            specs["fallback"]["providerFingerprint"],
        )
        for role in ("candidate", "fallback"):
            (row,) = specs[role]["deliveries"]
            self.assertEqual(row["path"], f"evaluation-01-{role}-delivery")
            self.assertEqual(
                digest(self.workspace / row["path"] / "SHA256SUMS"), row["sha256"]
            )
        checkpoint = demo.calls(self.root)
        self.assertEqual(demo.cli(self.env, *args, returncode=1), result)
        self.assertEqual(demo.calls(self.root), checkpoint)
        self.assertFalse(self.candidate.with_name("active.json").exists())
        prepared = demo.read_json(self.workspace / "campaign.json")["prepared"]
        self.assertEqual(
            set(prepared), {"evaluation-01-candidate", "evaluation-01-fallback"}
        )
        for slot in prepared:
            state = demo.read_json(self.workspace / slot / "autonomy.json")
            self.assertEqual(prepared[slot], campaign.fingerprint(state["taskCard"]))

        first = (
            self.workspace / "evaluation-01-candidate",
            self.workspace / "evaluation-01-candidate-delivery",
        )
        saved = tuple(path.rename(path.with_suffix(".saved")) for path in first)
        try:
            with (
                patch.dict("os.environ", self.env, clear=True),
                self.assertRaisesRegex(ValueError, "receipted campaign run"),
            ):
                campaign.run(self.plan, self.workspace, trust=True)
            self.assertEqual(demo.calls(self.root), checkpoint)
        finally:
            for path, moved in zip(first, saved, strict=True):
                moved.rename(path)

        plan = demo.read_json(self.plan)
        plan["activation"] = "another.json"
        self.plan.write_text(json.dumps(plan), encoding="utf-8")
        with (
            patch.dict("os.environ", self.env, clear=True),
            self.assertRaisesRegex(ValueError, "changed"),
        ):
            campaign.run(self.plan, self.workspace, trust=True)

    def test_preflight_blocks_missing_trust_budget_mismatch_and_reused_manifests(self):
        plan = demo.read_json(self.plan)
        original = self.fallback.read_bytes()
        with (
            patch.dict("os.environ", self.env, clear=True),
            patch.object(campaign.autonomous, "execute") as execute,
        ):
            with self.assertRaisesRegex(ValueError, "explicit local-adapter trust"):
                campaign.run(self.plan, self.workspace)
            changed = demo.read_json(self.fallback)
            changed["budget"]["rounds"] = 1
            self.fallback.write_text(json.dumps(changed), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "share evaluator assets"):
                campaign.run(self.plan, self.workspace, trust=True)
            self.fallback.write_bytes(original)
            doubled = deepcopy(plan)
            doubled["evaluations"] *= 2
            self.plan.write_text(json.dumps(doubled), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "unused manifests"):
                campaign.run(self.plan, self.workspace, trust=True)
            execute.assert_not_called()
        self.assertFalse(self.workspace.exists())

    def test_preflight_rejects_nonfinite_duplicate_and_existing_activation(self):
        initial = self.plan.read_text(encoding="utf-8")
        with (
            patch.dict("os.environ", self.env, clear=True),
            patch.object(campaign.autonomous, "execute") as execute,
        ):
            for content in (
                initial.replace('"version": 1', '"version": 1, "version": 1'),
                initial.replace('"version": 1', '"version": NaN'),
            ):
                self.plan.write_text(content, encoding="utf-8")
                with self.assertRaises(ValueError):
                    campaign.run(self.plan, self.workspace, trust=True)
            self.plan.write_text(initial, encoding="utf-8")
            active = self.candidate.with_name("active.json")
            active.write_text('{"owner": true}', encoding="utf-8")
            with self.assertRaisesRegex(
                ValueError, "activation manifest already exists"
            ):
                campaign.run(self.plan, self.workspace, trust=True)
            execute.assert_not_called()
            self.assertEqual(demo.read_json(active), {"owner": True})

    def test_stale_prepared_protocol_blocks_before_auto_dispatch(self):
        with (
            patch.dict("os.environ", self.env, clear=True),
            patch.object(
                campaign.autonomous, "execute", return_value={"protocolHash": "stale"}
            ) as execute,
            self.assertRaisesRegex(ValueError, "prepared protocol"),
        ):
            campaign.run(self.plan, self.workspace, trust=True)
        execute.assert_called_once()
        self.assertTrue(execute.call_args.kwargs["prepare_only"])
        self.assertFalse((self.workspace / "matrix.json").exists())

    def test_qualified_activation_handoff_is_revalidated_once_and_resumable(self):
        from ispopt.workflow import evolution

        def made_up_verified_slot(_workspace, slot, _project, _freeze, _trust):
            (_workspace / slot["slot"]).mkdir(exist_ok=True)
            delivery = _workspace / f"{slot['slot']}-delivery"
            delivery.mkdir(exist_ok=True)
            checksum = delivery / "SHA256SUMS"
            checksum.write_text(slot["slot"], encoding="utf-8")
            return {
                "path": delivery.name,
                "sha256": digest(checksum),
            }

        def qualified(matrix_path):
            plan = demo.read_json(matrix_path)
            selected = {
                key: plan["candidate"][key]
                for key in ("strategyHash", "providerFingerprint")
            }
            return {"decision": "promote", "selected": selected}

        def activate(
            _matrix, candidate, _fallback, output, provider, *, expected_frozen
        ):
            self.assertEqual(provider, "local")
            self.assertEqual(set(expected_frozen), {"candidate", "fallback"})
            output.write_text(
                json.dumps({**demo.read_json(candidate), "mode": "single"}),
                encoding="utf-8",
            )

        with (
            patch.dict("os.environ", self.env, clear=True),
            patch.object(campaign, "_delivery", side_effect=made_up_verified_slot),
            patch.object(campaign.promotion, "promote", side_effect=qualified),
            patch.object(evolution, "activate", side_effect=activate) as called,
        ):
            first = campaign.run(self.plan, self.workspace, trust=True)
            second = campaign.run(self.plan, self.workspace, trust=True)
            self.assertEqual(first, second)
            called.assert_called_once()
            target = Path(first["activation"]["path"])
            self.assertEqual(target, self.candidate.with_name("active.json"))
            self.assertEqual(digest(target), first["activation"]["sha256"])
            target.write_text("{}", encoding="utf-8")
            with self.assertRaisesRegex(
                ValueError, "differs from the verified strategy"
            ):
                campaign.run(self.plan, self.workspace, trust=True)


if __name__ == "__main__":
    unittest.main()
