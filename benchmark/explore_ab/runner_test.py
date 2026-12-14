"""Read-only preflight of both released candidate interfaces."""

from copy import deepcopy
import os
from pathlib import Path
import shutil
import tempfile
import unittest

from benchmark.explore_ab import runner
from ispopt.explore.engine import Engine


class ReleasedArms(unittest.TestCase):
    def test_arm_projections_with_real_engine_on_throwaway_ledgers(self):
        stage = os.environ.get("ISPOPT_AB_PRECHECK_STAGE", "A")
        if not (runner.RUNS / stage / "manifest.json").is_file():
            self.skipTest(f"prepare {stage} to preflight its frozen interfaces")
        manifest = runner.frozen(stage)
        if any(
            runner.group_engine(stage, group).status()["attempted_slots"]
            for group in runner.GROUPS
        ):
            self.skipTest("both interface preflights require an unstarted stage")
        with tempfile.TemporaryDirectory(dir=runner.RUNS) as tmp:
            for group in ("direct1", "system1"):
                with self.subTest(group=group):
                    official = runner.group_engine(stage, group)
                    self.assertEqual(official.status()["attempted_slots"], 0)
                    work = Path(tmp) / group
                    shutil.copytree(official.directory, work)
                    engine = Engine(work, runner.Matf(), planner=official.planner)
                    request = runner.ask(engine, manifest, group)
                    baseline = request["context"]["baseline"]["graph"]
                    bad = deepcopy(baseline)
                    bad["nodes"][-1]["body"] = "return undefined_value;"
                    submitted = engine.tell(
                        {
                            "candidates": [
                                {
                                    "parent": "original",
                                    "hypothesis": "preflight duplicate",
                                    "graph": baseline,
                                },
                                {
                                    "parent": "original",
                                    "hypothesis": "preflight invalid integer body",
                                    "graph": bad,
                                },
                            ]
                        }
                    )
                    next_request = runner.ask(engine, manifest, group)
                    if group.startswith("direct"):
                        self.assertNotIn("plan", request)
                        self.assertNotIn("plan", next_request)
                        shown = runner.public_round(submitted)
                        self.assertNotIn("leaders", shown)
                        self.assertNotIn("failure_guidance", shown["attempts"][1])
                        self.assertNotIn(
                            "diagnostics",
                            next_request["context"]["history"][-1]["evaluation"],
                        )
                    else:
                        self.assertIn("plan", request)
                        self.assertIn(
                            "selected_history", next_request["plan"]["evidence"]
                        )
                        shown = submitted
                    self.assertEqual(
                        [a["status"] for a in shown["attempts"]], ["duplicate", "error"]
                    )
                    self.assertIn("undefined_value", shown["attempts"][1]["reason"])
                    self.assertEqual(
                        request["public"]["original_resource"],
                        manifest["original"]["resource"],
                    )
                    self.assertEqual(engine.status()["attempted_slots"], 2)
                    self.assertEqual(official.status()["attempted_slots"], 0)
                    self.assertFalse((official.directory / ".holdout.seed").exists())


if __name__ == "__main__":
    unittest.main()
