"""Check the actual C planner injection and direct redaction on cloned ledgers."""

from copy import deepcopy
from pathlib import Path
import shutil
import tempfile
import unittest

from . import runner as r
from . import stage_c


class StageC(unittest.TestCase):
    def test_both_arms(self):
        if not (stage_c.path() / "manifest.json").exists():
            self.skipTest("Stage C is not frozen")
        manifest = stage_c.frozen()
        from .planner_c import plan

        with tempfile.TemporaryDirectory(dir=r.RUNS) as work:
            for group in ("direct1", "system1"):
                official = stage_c.engine_for(group)
                self.assertEqual(official.status()["attempted_slots"], 0)
                directory = Path(work) / group
                shutil.copytree(official.directory, directory)
                engine = stage_c.engine_for(group, directory)
                direct = group.startswith("direct")
                self.assertIs(engine.planner, r.neutral_plan if direct else plan)
                request = r.ask(engine, manifest, group)
                self.assertEqual(request["slots"], 2)
                self.assertEqual("plan" in request, not direct)
                baseline = request["context"]["baseline"]["graph"]
                bad = deepcopy(baseline)
                bad["nodes"][-1]["body"] = "return undefined_value;"
                result = engine.tell(
                    {
                        "candidates": [
                            {
                                "parent": "original",
                                "hypothesis": "probe duplicate",
                                "graph": baseline,
                            },
                            {
                                "parent": "original",
                                "hypothesis": "probe compiler rejection",
                                "graph": bad,
                            },
                        ]
                    }
                )
                if direct:
                    result = r.public_round(result)
                    self.assertNotIn("plan", result)
                self.assertEqual(
                    [a["status"] for a in result["attempts"]], ["duplicate", "error"]
                )
                self.assertEqual(official.status()["attempted_slots"], 0)
                self.assertFalse((official.directory / ".holdout.seed").exists())
