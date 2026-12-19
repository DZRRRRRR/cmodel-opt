"""Incremental evidence must distinguish a new policy from a qualified incumbent."""

import json
from copy import deepcopy
import unittest
from unittest.mock import patch

import test_workflow_campaign as campaign_cases
import test_workflow_promotion as fixtures
from ispopt.workflow import campaign, promotion, strategy_comparison
from ispopt.workflow.project import lead_strategy_hash


def row(key, sample, saving, *, family="a", advantage=None, error=0):
    system = {
        "saving_pp": saving,
        "exact": not error,
        "error": dict.fromkeys(("mae", "p99", "max"), error),
    }
    delta = saving if advantage is None else advantage
    return {
        "stratum": key,
        "sample_set": sample,
        "commitments": {fixtures.token(sample)},
        "workpoint": {"moduleId": "denoise", "originalFamilyHash": family},
        "pairs": [({}, system, delta)],
        "cluster_delta_pp": delta,
    }


def arm(values, *, key="point", prefix="s", **kwargs):
    return [row(key, f"{key}-{prefix}-{i}", v, **kwargs) for i, v in enumerate(values)]


def compare(new, old):
    return strategy_comparison.compare(new, old, promotion._CRITICAL)


class StrategyComparisonTests(unittest.TestCase):
    def matrix(self, new, old):
        fixture = fixtures.PromotionTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        fixture.data["version"] = 2
        fixture.complete("candidate", delta=new)
        fixture.complete("fallback", delta=old)
        return fixture

    def test_two_qualified_strategies_still_need_a_positive_increment(self):
        for new, old, outcome in (
            (1, 20, "rollback"),
            (20, 20, "rollback"),
            (21, 20, "promote"),
        ):
            with self.subTest(new=new, old=old):
                report, calls = self.matrix(new, old).evaluate()
                self.assertEqual(calls, 48)
                self.assertTrue(report["requires_incumbent_improvement"])
                self.assertTrue(report["candidate"]["qualified"])
                self.assertTrue(report["fallback"]["qualified"])
                self.assertEqual(report["decision"], outcome)
                result = report["incumbent_comparison"]
                self.assertEqual(result["independent_workpoints"], 12)
                self.assertEqual(len(result["workpoints"]), 12)
                self.assertEqual(result["ci95_pp"], [new - old] * 2)
                self.assertEqual(result["passed"], new > old)
                self.assertEqual(
                    report["selected"]["strategyHash"],
                    fixtures.CANDIDATE if new > old else fixtures.FALLBACK,
                )

    def test_workflow_v2_cannot_downgrade_by_changing_matrix_version(self):
        fixture = self.matrix(10, 15)
        fixture.data["version"] = 1
        for role, policy in (("candidate", "adaptive"), ("fallback", "cost_first")):
            lead = {
                "version": 2,
                "maxActionsPerRound": 8,
                "providers": {
                    "lead": {
                        "kind": "openai-compatible",
                        "strategyFingerprint": fixtures.PROVIDER,
                    }
                },
                "policy": policy,
            }
            implementation = fixtures.token("implementation")
            strategy = lead_strategy_hash(implementation, lead)
            fixture.data[role]["strategyHash"] = strategy
            for ref in fixture.data[role]["deliveries"]:
                card = fixture.files[ref["path"]]["data"]["task-card.json"]
                card["leadResearch"] = lead
                card["identity"].update(
                    strategyHash=strategy, strategyImplementationHash=implementation
                )
        report, _ = fixture.evaluate()
        self.assertTrue(report["requires_incumbent_improvement"])
        self.assertEqual(report["decision"], "rollback")
        self.assertEqual(report["incumbent_comparison"]["mean_pp"], -5)

    def test_legacy_matrix_without_research_also_requires_incremental_evidence(self):
        fixture = self.matrix(6, 12)
        fixture.data["version"] = 1
        report, _ = fixture.evaluate()
        self.assertEqual(report["decision"], "rollback")
        self.assertTrue(report["requires_incumbent_improvement"])
        self.assertEqual(report["incumbent_comparison"]["mean_pp"], -6)

    def test_refuse_changed_assets_even_when_both_arms_qualify(self):
        fixture = self.matrix(15, 10)
        first = next(iter(fixture.files.values()))
        first["data"]["task-card.json"]["identity"]["sources"]["train"] = (
            fixtures.token("changed")
        )
        report, _ = fixture.evaluate()
        self.assertEqual(report["decision"], "rollback")
        comparison = report["incumbent_comparison"]
        self.assertIn("unmatched_workpoints_or_protocols", comparison["gaps"])
        self.assertIsNone(comparison["ci95_pp"])

    def test_grid_matches_complete_pairs_without_relying_on_row_order(self):
        left = arm([3, 40, 51])
        right = arm([1, 38, 49])
        result = compare(left, list(reversed(right)))
        self.assertTrue(result["passed"])
        self.assertEqual(result["paired_workpoints"], 1)
        self.assertEqual(result["ci95_pp"], [2, 2])
        independent = compare(left, arm([1, 38, 49], prefix="t"))
        self.assertEqual(independent["mean_pp"], 2)
        self.assertLess(independent["ci95_pp"][0], 0)
        self.assertIn("incumbent_improvement_not_established", independent["gaps"])

    def test_equal_workpoints_mixed_design_and_finite_small_variance(self):
        new = arm([12, 12]) + arm([14] * 4, key="other")
        old = arm([10, 10], prefix="other") + arm([10] * 4, key="other")
        report = compare(new, old)
        self.assertEqual(report["ci95_pp"], [3, 3])
        self.assertEqual(
            (report["paired_workpoints"], report["independent_workpoints"]), (1, 1)
        )
        tiny = compare(arm([1e-90, 2e-90]), arm([0, 0]))
        self.assertEqual(tiny["critical_df"], 1)
        self.assertLess(tiny["ci95_pp"][0], 0)

    def test_ambiguous_pairing_must_not_generate_a_confidence_interval(self):
        old = arm([10, 10])
        conflict = arm([20, 20], prefix="other")
        conflict[0]["commitments"] = old[0]["commitments"]
        partial = [arm([20, 20])[0], arm([20, 20], prefix="other")[1]]
        incompatible = row("other", old[0]["sample_set"], 20)
        for candidate, expected in (
            (arm([20]), "unbalanced_independent_deliveries"),
            (arm([20, 20], key="moved"), "unmatched_workpoints_or_protocols"),
            (partial, "partially_paired_sample_sets"),
            (conflict, "holdout_sample_identity_conflict"),
            ([incompatible, *arm([20, 20])], "sample_set_workpoint_conflict"),
            ([*arm([20, 20]), *arm([21])], "sample_set_workpoint_conflict"),
        ):
            with self.subTest(expected=expected):
                result = compare(candidate, old)
                self.assertFalse(result["passed"])
                self.assertIn(expected, result["gaps"])
                self.assertIsNone(result["mean_pp"])
                self.assertIsNone(result["ci95_pp"])

    def test_family_or_direct_regression_cannot_be_hidden_by_a_large_gain(self):
        other = {"key": "other", "family": "b"}
        old = arm([10, 10]) + arm([10, 10], **other)
        for saved, advantage in ((9, 12), (12, 9)):
            new = arm([30, 30]) + arm([saved, saved], advantage=advantage, **other)
            result = compare(new, old)
            self.assertGreater(result["ci95_pp"][0], 0)
            self.assertIn("incumbent_family_regression", result["gaps"])
            self.assertFalse(result["passed"])

    def test_quality_guard_sees_pair_and_independent_mean_regressions(self):
        for prefix in ("s", "other"):
            old = arm([10, 10], error=2)
            old[0] = row("point", "point-s-0", 10, error=0)
            new = arm([12, 12], prefix=prefix, error=2)
            result = compare(new, old)
            self.assertGreater(result["ci95_pp"][0], 0)
            self.assertTrue(result["workpoints"][0]["quality_regression"])
            self.assertIn("incumbent_quality_regression", result["gaps"])

    def test_research_work_and_visible_inputs_must_match_before_a_campaign_runs(self):
        fixture = campaign_cases.CampaignTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        original = json.loads(fixture.fallback.read_text())
        with (
            patch.dict("os.environ", fixture.env, clear=True),
            patch.object(campaign.autonomous, "execute") as execute,
        ):
            for change in (
                {"brief": "another task"},
                {"maxActionsPerRound": 16},
                {
                    "developmentProbes": not original["leadResearch"].get(
                        "developmentProbes", False
                    )
                },
                {"developmentInterventions": True},
            ):
                with self.subTest(change=change):
                    updated = deepcopy(original)
                    updated["leadResearch"].update(change)
                    fixture.fallback.write_text(json.dumps(updated))
                    with self.assertRaisesRegex(ValueError, "share evaluator assets"):
                        campaign.run(fixture.plan, fixture.workspace, trust=True)
            execute.assert_not_called()


if __name__ == "__main__":
    unittest.main()
