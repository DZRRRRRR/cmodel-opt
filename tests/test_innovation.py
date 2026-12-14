"""Integration tests using actual C++ binaries. Planners and physical costs are fixtures."""

import json
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
import unittest

import numpy as np

from ispopt import innovation as lab
from ispopt.intcode import compile_body
from ispopt.kernel import Kernel
from ispopt.lab import finish as old_finish

ROOT = Path(__file__).resolve().parents[1]


def edit(body, parent="B", track="E"):
    return dict(parent=parent, track=track, hypothesis="测试", body=body)


class SourceCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name)
        self.folder = self.tmp / "experiment"

    def submit(self, edits, tests=None):
        path = self.tmp / "plan.json"
        path.write_text(
            json.dumps(dict(understanding="test", edits=edits, tests=tests or []))
        )
        return lab.step(self.folder, proposal_file=path)

    def task(self, conditional=False, hidden=False):
        ref = self.tmp / "original.h"
        ref.write_text(
            "inline int reference(const int *p, int t) {return "
            + (
                "p[0]==123 ? p[3] : p[4]"
                if conditional
                else "(p[3]+p[4]+p[4]+p[5]+2)/4"
            )
            + ";}"
        )
        arrays = {}
        for i, key in enumerate(("train", "dev", "holdout")):
            p = (np.arange(72).reshape(8, 3, 3) ** 2 + 77 * i) % 1024
            p[:, 0, 0] = 123 if hidden and key == "holdout" else 8
            x = p.reshape(8, 9)
            g = (
                np.where(x[:, 0] == 123, x[:, 3], x[:, 4])
                if conditional
                else (x[:, 3] + 2 * x[:, 4] + x[:, 5] + 2) // 4
            )
            arrays.update(
                {
                    key: p.astype(np.uint16),
                    key + "_gold": g,
                    key + "_scene": np.repeat(key, 8),
                }
            )
        dataset = self.tmp / "patches.npz"
        np.savez(dataset, **arrays)
        return ref, dataset

    def executable(self, name, code):
        path = self.tmp / (name + ".py")
        path.write_text("import sys,json\nb=json.load(sys.stdin)\n" + code)
        return shlex.join([sys.executable, str(path)])

    def test_three_round_replay(self):
        state = lab.initialize(self.folder)
        self.assertEqual(state["analysis"]["rows"], [0, 4])
        self.assertEqual(len(state["intervention"]["row_changes"]), 5)
        for name in ["first", "second", "third"]:
            lab.step(
                self.folder, proposal_file=ROOT / f"examples/innovation/{name}.json"
            )
        rows = lab.current(self.folder)["history"]
        self.assertEqual(rows[0]["dev"]["max"], 0)
        self.assertGreater(rows[1]["dev"]["mae"], rows[4]["dev"]["mae"])
        self.assertEqual(rows[4]["analysis"]["rows"], [1, 3])
        self.assertIn("v_score", (self.folder / "kernels/c005.diff").read_text())
        self.assertNotIn("holdout", (self.folder / "brief.json").read_text())
        final = lab.finish(self.folder)
        self.assertEqual(final["locked"], "c005")
        self.assertEqual(final, lab.finish(self.folder))
        with self.assertRaises(ValueError):
            self.submit([])

    def test_autonomous_non_gate_custom_source(self):
        ref, data = self.task()
        area = self.executable(
            "area",
            """assert b["threshold"]==12 and "header" in b
v=100 if b["entry"]=="reference" else 90
print(json.dumps({"unit":"mock","total":v,"breakdown":{"logic":v}}))""",
        )
        planner = self.executable(
            "planner",
            """assert "holdout" not in json.dumps(b) and b["shape"]==[3,3]
assert "p[3]+p[4]" in b["reference.h"]
def make(body,parent="B"):
    return dict(body=body,hypothesis="h",track="E",parent=parent)
if b["round"]==1:
    print("wrong format")
elif b["round"]==2:
    assert b["last_rounds"][-1]["error"]
    print(json.dumps({"understanding":"test","edits":[make("if(t) return p[4];"),make("return p[4];")]}))
else:
    bad,wrong=b["history"]
    assert bad["status"]=="error" and "编译" in bad["reasons"][0]
    assert wrong["probe_witness"]["gold"]!=wrong["probe_witness"]["actual"]
    fix=make("return (p[3]+(p[4]<<1)+p[5]+2)>>2;",wrong["id"])
    print(json.dumps({"understanding":"repair","edits":[fix]}))
""",
        )
        proc = subprocess.run(
            [
                sys.executable,
                "-B",
                "-m",
                "ispopt",
                "innovate",
                "run",
                "--out",
                str(self.folder),
                "--reference",
                str(ref),
                "--dataset",
                str(data),
                "--area-tool",
                area,
                "--planner",
                planner,
                "--rounds",
                "3",
            ],
            text=True,
            capture_output=True,
            cwd=ROOT,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
        s = lab.current(self.folder)
        self.assertEqual(s["final"]["chosen"], "c003")
        self.assertEqual(s["final"]["holdout"]["changed"], 0)
        self.assertAlmostEqual(s["history"][-1]["saving_pct"], 10)

    def test_new_counterexample_disqualifies_old_winner(self):
        ref, data = self.task(conditional=True)
        lab.initialize(self.folder, reference=ref, dataset=data)
        self.submit([edit("return p[4];")])
        self.assertEqual(lab.current(self.folder)["history"][0]["status"], "eligible")
        self.submit(
            [],
            tests=[
                {
                    "patch": [[123, 0, 0], [50, 100, 40], [0, 0, 0]],
                    "predicted": 100,
                    "hypothesis": "outer",
                }
            ],
        )
        state = lab.current(self.folder)
        self.assertEqual(state["tests"][-1]["actual"], 50)
        self.assertEqual(state["history"][0]["status"], "rejected")
        self.assertEqual(lab.finish(self.folder)["chosen"], "B")

    def test_holdout_rollback_and_cross_mode(self):
        ref, data = self.task(conditional=True, hidden=True)
        lab.initialize(self.folder, reference=ref, dataset=data)
        self.submit([edit("return p[4];")])
        with self.assertRaisesRegex(ValueError, "不匹配"):
            old_finish(self.folder)
        self.assertEqual(lab.finish(self.folder)["chosen"], "B")
        self.assertEqual(lab.current(self.folder)["locked"], "c001")

    def test_rejected_code_does_not_block_batch(self):
        lab.initialize(self.folder)
        self.submit(
            [
                edit("return bad();"),
                edit("int i = p[0];return p[i];"),
                edit("return p[12];"),
                edit("return  p[12];"),
            ]
        )
        state = lab.current(self.folder)
        self.assertEqual(
            [r["status"] for r in state["history"]],
            ["error", "error", "rejected", "duplicate"],
        )
        self.assertFalse((self.folder / "kernels/c001.h").exists())
        self.assertFalse((self.folder / "kernels/c004.h").exists())

    def test_grammar(self):
        for body in [
            "return *p;",
            "#include <cstdio>",
            "return p[-1];",
            "return p[25];",
            "while(1){}",
            "return 1;} int f(){return 0;",
            "int x; return x;",
            "t=1;return t;",
            "return p[4]++;",
            "int x=0;for(int i=0;i<25;++i){i=0;}return x;",
            "return bad();",
            "return (int)0;",
        ]:
            with self.subTest(body=body), self.assertRaises(ValueError):
                compile_body(body, 5, 5)
        _, a = compile_body("int i=p[0];return p[i];", 5, 5)
        self.assertEqual(a["rows"], [0, 4])

    def test_checked_execution(self):
        for body in ("return 1/p[0];", "return p[0]+2147483647;"):
            code, _ = compile_body(body, 1, 1)
            with Kernel(code, "candidate(p,arg)", pixels=1, checked=True) as k:
                with self.assertRaises(ValueError):
                    k(np.array([[[0]], [[4]]]))


if __name__ == "__main__":
    unittest.main()
