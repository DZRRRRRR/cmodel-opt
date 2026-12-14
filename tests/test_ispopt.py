import io
import json
from pathlib import Path
import shlex
import sys
import tempfile
import unittest
from unittest.mock import patch

import numpy as np

from examples.structure_search import actions, features, probes, scenes
from ispopt import lab, ollama
from ispopt.evaluation import resources, synthetic
from ispopt.kernel import Structure, EXACT, generate, Kernel, RUN
from ispopt.planner import validate_batch

ROOT = Path(__file__).resolve().parents[1]


class Case(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.folder = self.root / "lab"

    def proposal(self, batch):
        path = self.root / "proposal.json"
        path.write_text(json.dumps(batch))
        return lab.step(self.folder, proposal_file=path)

    def command(self, text):
        script = self.root / f"driver{len(list(self.root.glob('*.py')))}.py"
        script.write_text("import sys,json\ndata=json.load(sys.stdin)\n" + text)
        return shlex.join([sys.executable, str(script)])

    def test_cpp_matches_numpy(self):
        rng = np.random.default_rng(42)
        p = np.concatenate(
            [
                scenes(13, 60),
                probes(),
                rng.integers(0, 1024, (500, 5, 5)),
                np.full((1, 5, 5), 1023),
                np.zeros((1, 5, 5), dtype=int),
            ]
        )
        c, m = actions(p)
        with Kernel(generate(EXACT, 12), RUN) as k:
            np.testing.assert_array_equal(
                k(p, 625 * 12**2), np.where(np.var(p, axis=(1, 2)) <= 144 + 1e-10, m, c)
            )
        for spec, name in [
            (Structure("3x5", "sad", "vote", True), "guard"),
            (Structure("5x5", "excess"), "excess5"),
            (Structure("3x5", "sad", "mixed"), "mixed"),
        ]:
            _, bits, score, veto = next(row for row in features(p) if row[0] == name)
            self.assertEqual(bits, spec.line_bits)
            with Kernel(generate(spec, 12), RUN) as k:
                np.testing.assert_array_equal(k(p, -1), np.where(veto, -1, score))
                np.testing.assert_array_equal(
                    k(p, 147), np.where((score <= 147) & ~veto, m, c)
                )

    def test_interactive_and_lock(self):
        s = lab.initialize(self.folder)
        self.assertEqual(s["intent"]["binary_choice_bound"], 43)
        self.assertEqual(s["history"][0]["dev"]["changed"], 0)
        for i in (1, 2):
            lab.step(self.folder, ROOT / f"examples/round{i}.json")
        brief = json.loads((self.folder / "brief.json").read_text())
        self.assertNotIn("holdout", json.dumps(brief))
        self.assertEqual([x["actual"] for x in brief["probes"]["tests"]], [560, 517])
        self.assertTrue(brief["frontier"])
        result = lab.finish(self.folder)
        self.assertEqual(result["chosen"], "protected")
        self.assertLessEqual(result["holdout"]["max"], 57)
        self.assertEqual(lab.finish(self.folder), result)
        with self.assertRaisesRegex(ValueError, "锁定"):
            lab.step(self.folder)

    def test_bad_baseline_blocks_search(self):
        data = synthetic(12)
        data["dev_gold"][0] ^= 1
        path = self.root / "data.npz"
        np.savez(path, **data)
        with self.assertRaisesRegex(ValueError, "未复现"):
            lab.initialize(self.folder, dataset=path)
        self.assertFalse((self.folder / "state.json").exists())

    def test_replay_fails_closed_and_custom_archive(self):
        # Unsigned data, deliberately easy dev and a held-out counterexample.
        data = {}
        for split in ("train", "dev", "holdout"):
            p = probes()[1:2] if split == "holdout" else probes()[:1]
            data[split] = p.astype(np.uint16)
            data[split + "_gold"] = np.array(
                [560 if split == "holdout" else 517], dtype=np.uint16
            )
            data[split + "_scene"] = np.array(["edge"])
        path = self.root / "data.npz"
        np.savez(path, **data)
        lab.initialize(
            self.folder,
            dataset=path,
            reference=ROOT / "ispopt/reference.h",
            max_error=50,
        )
        self.proposal(
            {
                "proposals": [
                    {
                        "id": "wide",
                        "parent": "B",
                        "hypothesis": "验证外行缺失",
                        "structure": {"window": "3x5", "metric": "sad"},
                    }
                ]
            }
        )
        result = lab.finish(self.folder)
        self.assertEqual((result["locked"], result["chosen"]), ("wide", "B"))
        self.assertEqual(result["holdout"]["max"], 43)

    def test_planner_and_area_process(self):
        area = self.command("""assert 'header' in data
v=100 if data["entry"]=="reference" else 87
print(json.dumps({"total":v,"unit":"mock","breakdown":{"logic":v}}))""")
        lab.initialize(self.folder, area_tool=area)
        planner = self.command("""assert 'holdout' not in json.dumps(data)
print(json.dumps(data['example']))""")
        self.assertEqual(
            lab.step(self.folder, planner=planner)["evaluated"], ["wide_test"]
        )
        self.assertEqual(lab.finish(self.folder)["chosen"], "exact")
        with self.assertRaisesRegex(ValueError, "单位"):
            resources(area, "", EXACT, 12, "other")
        bad = self.command(
            """print('{"total":NaN,"unit":"a","breakdown":{"logic":2}}')"""
        )
        with self.assertRaises(ValueError):
            resources(bad, "", EXACT, 12)

    def test_adversarial_probe_rechecks_survivors(self):
        data = {}
        p = probes()[:1]
        p[0, 2, 2] = 572
        for split in ("train", "dev", "holdout"):
            data[split] = p
            data[split + "_gold"] = np.array([519])
            data[split + "_scene"] = np.array(["probe"])
        path = self.root / "archive.npz"
        np.savez(path, **data)
        lab.initialize(self.folder, dataset=path, max_error=50)
        self.proposal(
            {
                "proposals": [
                    {
                        "id": "wide",
                        "parent": "B",
                        "hypothesis": "三行视野",
                        "structure": {"window": "3x5", "metric": "sad"},
                    }
                ]
            }
        )
        self.assertEqual(lab.read(self.folder)["history"][-1]["status"], "eligible")
        p[0, 4, :] = 608
        self.proposal(
            {
                "proposals": [],
                "tests": [
                    {
                        "hypothesis": "外行出现阶跃",
                        "patch": p[0].tolist(),
                        "predicted": 572,
                    }
                ],
            }
        )
        row = lab.read(self.folder)["history"][-1]
        self.assertEqual(row["probe_max"], 53)
        self.assertEqual(row["status"], "rejected")
        self.assertEqual(lab.finish(self.folder)["chosen"], "B")

    def test_rule_loop_and_strict_threshold(self):
        lab.initialize(self.folder, max_error=0, max_mae=0)
        for i in range(3):
            result = lab.step(self.folder)
            if not result["evaluated"]:
                break
        state = lab.read(self.folder)
        self.assertGreaterEqual(state["round"], 2)
        self.assertTrue(any("dev" not in r for r in state["history"]))
        self.assertEqual(lab.finish(self.folder)["chosen"], "B")

    def test_validation_and_dedup(self):
        state = {"history": []}
        plan = {
            "id": "ok",
            "parent": "B",
            "hypothesis": "a",
            "structure": {"window": "3x5", "metric": "sad"},
        }
        good, skipped = validate_batch(
            {"proposals": [plan, dict(plan, id="twin")]}, state
        )
        self.assertEqual((len(good), skipped), (1, ["twin"]))
        for bad in [
            dict(plan, id="../a"),
            dict(plan, parent="missing"),
            dict(plan, area=0),
            dict(plan, structure={"window": "5x5", "metric": "abs()"}),
            dict(plan, structure={"window": "5x5", "metric": "sad", "guard": 1}),
        ]:
            with self.assertRaises(ValueError):
                validate_batch({"proposals": [bad]}, state)
        with self.assertRaises(ValueError):
            validate_batch(
                {
                    "proposals": [],
                    "tests": [{"hypothesis": "a", "predicted": 5, "patch": [[]]}],
                },
                state,
            )

    def test_frozen_files(self):
        lab.initialize(self.folder)
        (self.folder / "dev.npz").write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "冻结"):
            lab.step(self.folder)

    def test_ollama_format(self):
        with patch("ispopt.ollama.build_opener") as opener:
            opener.return_value.open.return_value = io.BytesIO(
                json.dumps({"message": {"content": '{"proposals":[]}'}}).encode()
            )
            self.assertEqual(
                ollama.propose("fake", {"question": "a"}), {"proposals": []}
            )
            request = opener.return_value.open.call_args.args[0]
            self.assertEqual(json.loads(request.data)["stream"], False)


if __name__ == "__main__":
    unittest.main()
