"""Check the verified v4 walkthrough and its detached public workbench."""

import json
import os
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from ispopt.workflow import science
from scripts import lead_demo, research_v4_demo


class ResearchV4DemoTests(unittest.TestCase):
    def test_verified_fixture_shows_meaningful_evidence_and_redacts_workbench(self):
        try:
            science.evaluate("result = x + 1", {"x": [0]})
        except ValueError as error:
            if os.environ.get("ISPOPT_TEST_REQUIRE_SANDBOX") != "1" and any(
                reason in str(error) for reason in ("sandbox", "NumPy", "interpreter")
            ):
                self.skipTest(str(error))
            raise

        with TemporaryDirectory(prefix="research-v4-test-") as directory:
            root = Path(directory)
            report, studio = root / "demo.html", root / "studio.html"
            result = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "scripts.research_v4_demo",
                    str(report),
                    "--studio-output",
                    str(studio),
                ],
                cwd=lead_demo.ROOT,
                capture_output=True,
                text=True,
                timeout=60,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            walkthrough = report.read_text(encoding="utf-8")
            for phrase in (
                "192 点，最大效应绝对残差 0",
                "64 点，最大效应绝对残差 0",
                "同域修复 96 点，新增超差 0 点",
                "候选偏离交接结构",
                "配对对照 c004，相对对照 -20",
                "配对对照（用于 c003）",
                "研究组 62",
                "生成了 3 条经验",
                "新策略的效果仍需独立验证",
            ):
                self.assertIn(phrase, walkthrough)
            public_page = studio.read_text(encoding="utf-8")
            for phrase in (
                lead_demo.PRIVATE_MARKER,
                research_v4_demo.adapter.V4_ORIGINAL,
                "Isolate gain.",
                research_v4_demo.PLAN["model"]["baseline"],
                "result = x + y // 2",
                "最大效应绝对残差",
                "相对对照 -20",
            ):
                self.assertNotIn(phrase, public_page)
            embedded = re.search(
                r'<script type="application/json" id="studio-data">(.*?)</script>',
                public_page,
                re.DOTALL,
            )
            (case,) = json.loads(embedded[1])["cases"]
            self.assertEqual(case["autonomy"]["execution"], "delivered")
            self.assertEqual(set(case["autonomy"]["leadResearch"]), {"system-01"})
            round_one, _ = case["autonomy"]["leadResearch"]["system-01"]
            intervention, counterexample, repair, *_ = round_one["steps"]
            self.assertEqual(
                (
                    intervention["action"],
                    intervention["checked"],
                    intervention["source"],
                ),
                ("intervene", 256, "graph_exhaustive"),
            )
            self.assertEqual(
                (counterexample["status"], repair["status"]),
                ("counterexample", "supported"),
            )
            for row in round_one["steps"]:
                self.assertFalse(
                    row.keys()
                    & {"records", "code", "spec", "fit", "witness", "residuals"}
                )


if __name__ == "__main__":
    unittest.main()
