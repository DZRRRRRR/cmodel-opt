"""Render public and private notebook evidence from a local integer fixture."""

from copy import deepcopy
import unittest

from ispopt.workflow import investigation
from ispopt.workflow.research_notebook import markdown


_PURPOSE = "保留状态幅值并检验压缩能否减少重复读取"
_PRINCIPLE = "用低位信号表示状态"
_NEXT = "在相同输入下比较新增低位和保留原状态的开销"
_GRAPH = {"nodes": [{"id": "point", "body": "return p[0];"}], "output": "point"}


def _proposal(
    identifier,
    signals,
    alternative,
    principle=_PRINCIPLE,
    *,
    reference="x",
    tolerance=0,
):
    return {
        "action": "test",
        "id": identifier,
        "node": "point",
        "bindings": {"x": "p[0]"},
        "principle": principle,
        "assumption": "可见信号足以重建输出",
        "rival": "不同幅值可以具有相同低位",
        "prediction": "边界输入可以区分两个解释",
        "eliminated_work": "减少原始状态的重复读取",
        "counterexample": "低位相同但幅值不同的两组输入",
        "signals": signals,
        "claim": {
            "variables": {"x": [0, 3]},
            "reference": reference,
            "alternative": alternative,
            "tolerance": tolerance,
        },
    }


def _records(*, reference="x", trial_rows=None, conclude=True):
    artifacts = {
        "understand": {
            "purpose": _PURPOSE,
            "mechanisms": [
                {
                    "node": "point",
                    "role": "原样输出状态幅值",
                    "necessity": "零与非零需要区分",
                    "evidence": "原节点读取第一个端口直接产生整数输出",
                }
            ],
            "unknowns": ["真实负载中的极值频率"],
        },
        "model": {
            "models": [
                {
                    "id": "m1",
                    "node": "point",
                    "law": "输出等于输入状态",
                    "bindings": {"x": "p[0]"},
                    "domain": {"x": [0, 3]},
                    "reference": reference,
                    "invariants": ["幅值顺序须保留"],
                }
            ]
        },
        "challenge": {
            "challenges": [
                {
                    "id": "q1",
                    "model": "m1",
                    "assumption": "奇偶性决定输出",
                    "rival": "完整幅值可能决定输出",
                    "distinguishing_input": "比较零与二",
                    "falsifier": "两者输出不同即可否定假设",
                }
            ]
        },
        "invent": {
            "ideas": [
                {
                    "id": identifier,
                    "challenge": "q1",
                    "principle": principle,
                    "assumption": "同一表示对应唯一参考输出",
                    "eliminated_work": "减少读取",
                    "counterexample": "两个被合并的输入具有不同输出",
                }
                for identifier, principle in (
                    ("d1", _PRINCIPLE),
                    ("d2", "用单个常量表示状态"),
                )
            ]
        },
    }
    facts, trials, records = {}, [], []
    for phase, artifact in artifacts.items():
        entry = investigation.accept(
            {
                "phase": phase,
                "context": {
                    "original_graph": _GRAPH,
                    "investigation": {"foundation": facts, "steps": trials},
                },
            },
            artifact,
        )
        facts[phase] = entry["artifact"]
        records.append(entry)
    packet = {
        "phase": "investigate",
        "context": {"investigation": {"foundation": facts, "steps": trials}},
    }
    if trial_rows is None:
        trial_rows = (
            _proposal("d1", ["x%2"], "x%2"),
            _proposal("d1", ["x%2", "x//2"], "(x//2)*2+x%2", "用商和低位共同表示状态"),
            _proposal("d2", ["0"], "0", "用单个常量表示状态"),
        )
    for row in trial_rows:
        entry = investigation.accept(packet, row)
        trials.append(entry)
        records.append(entry)
    if conclude:
        records.append(
            investigation.accept(
                packet,
                {
                    "action": "conclude",
                    "selected": ["d1"],
                    "reason": "复试在声明域内区分了全部参考输出",
                    "next_test": _NEXT,
                },
            )
        )
    return records


def _report(records, *, disclose=False, turn=1, stop="concluded"):
    report = {
        "round": turn,
        "stop": stop,
        "selected": ["d1"] if stop == "concluded" else [],
        "steps": [
            {"index": index, **investigation._reading(record)}
            for index, record in enumerate(records, 1)
        ],
    }
    if disclose:
        report["records"] = records
    return report


def _study(*reports):
    return {"groups": {"single-01": {"investigation": list(reports)}}}


def _lead_replay_notebook():
    selection = {
        "winner": "r1a1",
        "rival": "r1a2",
        "support": "r1a3",
        "challenge": "r1a4",
    }
    records, steps = [], []
    worst = {
        "sequence": "PRIVATE_SEQUENCE",
        "frame": "private-frame",
        "block": "private-block",
        "point": "private-point",
        "inputs": {"x": 79},
        "original": 11,
        "changed": 7,
        "observed_effect": -4,
        "predicted_effect": -1,
        "residual": 3,
    }
    for index, prediction in enumerate(("-x", "0"), 1):
        spec = {
            "replay": "PRIVATE_REPLAY",
            "bindings": {"x": "PRIVATE_FEATURE"},
            "prediction": prediction,
            "tolerance": 1,
        }
        steps.append(
            {
                "id": f"r1a{index}",
                "role": "lead",
                "action": "hypothesis",
                "status": "recorded",
                "parents": [],
            }
        )
        records.append(
            {
                "id": f"r1a{index}",
                "proposal": {
                    "observation": "PRIVATE_OBSERVATION",
                    "mechanism": f"candidate {index}",
                    "model": "PRIVATE_MODEL",
                    "assumption": "PRIVATE_ASSUMPTION",
                    "falsifier": "PRIVATE_FALSIFIER",
                    "experiment": {"action": "intervene", "spec": spec},
                },
                "evidence": {"status": "recorded"},
            }
        )
        status = "supported" if index == 1 else "counterexample"
        steps.append(
            {
                "id": f"r1a{index + 2}",
                "role": "lead",
                "action": "intervene",
                "status": status,
                "parents": [f"r1a{index}"],
                "source": "development_intervention",
                "checked": 8,
            }
        )
        records.append(
            {
                "id": f"r1a{index + 2}",
                "proposal": {"spec": spec},
                "evidence": {
                    "status": status,
                    "source_node": "PRIVATE_NODE",
                    "observation_node": "PRIVATE_OUTPUT",
                    "change": {"kind": "fix", "value": 0},
                    "tolerance": 1,
                    "splits": {
                        "development": {
                            "rows": 4,
                            "changed_rows": 2,
                            "max_error": 0,
                            "violating_rows": 0,
                        },
                        "challenge": {
                            "rows": 4,
                            "changed_rows": 3,
                            "max_error": 3,
                            "violating_rows": 1,
                            "worst": worst,
                        },
                    },
                },
            }
        )
    steps.append(
        {
            "id": "r1a5",
            "role": "lead",
            "action": "handoff",
            "status": "handed_off",
            "parents": ["r1a1", "r1a3"],
            "depth": {"kind": "selection", **selection},
        }
    )
    records.append(
        {
            "id": "r1a5",
            "proposal": {"selection": {**selection, "reason": "PRIVATE_SELECTION"}},
            "evidence": {},
        }
    )
    steps.sort(key=lambda row: row["id"])
    report = {
        "round": 1,
        "selected": ["r1a1", "r1a3"],
        "records": records,
        "steps": steps,
    }
    return {"groups": {"single-01": {"leadResearch": [report]}}}


class ResearchNotebookTests(unittest.TestCase):
    def test_deep_lead_notebook_displays_precommit_and_replay_details_only_privately(
        self,
    ):
        payload = _lead_replay_notebook()
        public = markdown(payload)
        self.assertIn("竞争模型 `r1a2`、挑战读数 `r1a4`", public)
        self.assertIn("同输入开发干预回放", public)
        self.assertNotIn("PRIVATE", public)
        self.assertNotIn("预注册参数", public)
        self.assertNotIn("最大误差点", public)

        private = markdown(payload, private=True)
        self.assertEqual(private.count("预注册实验"), 2)
        for text in (
            "原始观察",
            "PRIVATE&#95;OBSERVATION",
            "数学模型",
            "模型假设",
            "反证条件",
            "选型理由",
            "竞争模型 `r1a2`、挑战读数 `r1a4`",
            "固定输出为 0",
            "开发子集 — 检查 4 点，输出改变 2 点，超差 0 点，最大绝对误差 0",
            "挑战子集 — 检查 4 点，输出改变 3 点，超差 1 点，最大绝对误差 3",
            "最大误差点 `PRIVATE_SEQUENCE`",
            "输入 `x=79`",
            "干预前 11，干预后 7",
            "实际效应 -4，预测效应 -1，残差 3",
        ):
            self.assertIn(text, private)

    def test_public_report_has_stop_status_selection_and_local_metrics_only(self):
        report = _report(_records())
        report["steps"][4]["payload"] = "private input record"
        result = markdown(_study(report))
        for public in (
            "已提交筛选结论",
            "入选路线 — `d1`",
            "可见信号不足以区分参考输出",
            "4 / 4（穷举）",
            "重建最坏误差下界",
            "单变量补位候选的最少位数为 2",
        ):
            self.assertIn(public, result)
        for private in (
            _PURPOSE,
            _PRINCIPLE,
            _NEXT,
            "x%2",
            "x=2",
            "private input record",
        ):
            self.assertNotIn(private, result)

    def test_private_notebook_connects_mechanism_through_repair_and_next_test(self):
        result = markdown(_study(_report(_records(), disclose=True)))
        for field in (
            _PURPOSE,
            "原机制与保留义务",
            "原始节点 `point`",
            "变量绑定 — `x` 对应 p&#91;0&#93;",
            "声明域 — `x` ∈ `[0, 3]`",
            "幅值顺序须保留",
            "模型 `m1`",
            "挑战 `q1`",
            "竞争解释 — 完整幅值可能决定输出",
            "辨别输入 — 比较零与二",
            _PRINCIPLE,
            "重建可见的信号 — `x%2`",
            "信号碰撞反例",
            "可见信号相同，为 `[0]`",
            "输入甲 `x=0` 的参考输出为 0",
            "输入乙 `x=2` 的参考输出为 2",
            "下界 — 1",
            "给 `x` 追加最低 2 位",
            "路线 `d1`（复试）",
            "重建公式 — `(x//2)*2+x%2`",
            "复试在声明域内区分了全部参考输出",
            _NEXT,
        ):
            self.assertIn(field, result)
        self.assertLess(
            result.index("原机制与保留义务"), result.index("局部数学律与适用域")
        )
        self.assertLess(
            result.index("设计假设与竞争解释"), result.index("辨别试验与修复")
        )
        self.assertLess(
            result.index("路线 `d1`（复试）"), result.index("筛选与下一项辨别试验")
        )

    def test_source_mismatch_and_decoder_violation_name_distinct_witnesses(self):
        mismatch = _report(
            _records(
                reference="x+1",
                trial_rows=(_proposal("d1", ["x"], "x+1", reference="x+1"),),
                conclude=False,
            ),
            disclose=True,
            stop="step_limit",
        )
        decoder = _report(
            _records(
                trial_rows=(
                    _proposal("d2", ["0"], "0"),
                    _proposal("d1", ["x%2"], "x", tolerance=1),
                ),
                conclude=False,
            ),
            disclose=True,
            turn=2,
            stop="step_limit",
        )
        result = markdown(_study(mismatch, decoder))
        self.assertIn(
            "源码反例 — 输入 `x=0`，原源码输出 0，声明参考输出 1，绝对差 1", result
        )
        self.assertIn("已达局部试验步数上限", result)
        self.assertIn("第 2 轮深研", result)
        self.assertIn("重建依赖反例", result)
        self.assertIn(
            "输入甲 `x=0` 的重建输出为 0，输入乙 `x=2` 的重建输出为 2", result
        )

    def test_empty_interrupted_and_legacy_study_have_readable_fallbacks(self):
        self.assertIn("暂无已记录的研究组", markdown({"groups": {}}))
        report = {
            "round": 1,
            "steps": [{"index": 1, "status": "interrupted"}],
            "selected": [],
            "stop": "fallback",
        }
        legacy = {
            "status": "ready",
            "selected": ["r1"],
            "stages": [
                {"phase": "behavior", "status": "completed"},
                {"phase": "critique", "status": "completed"},
            ],
            "routes": [
                {
                    "id": "r1",
                    "verdict": "advance",
                    "status": "shortlisted",
                    "check": {
                        "status": "exhaustive_domain",
                        "checked": 4,
                        "domain_size": "4",
                    },
                }
            ],
        }
        result = markdown(
            {
                "groups": {
                    "single-01": {"investigation": [report]},
                    "single-02": {"investigation": []},
                    "single-03": legacy,
                }
            }
        )
        for field in (
            "调用中断",
            "入选路线 — 无",
            "尚无深研轮次",
            "行为归纳 — 完成",
            "源码批判 — 完成",
            "路线 `r1` — 建议继续，纳入候选清单",
        ):
            self.assertIn(field, result)
        self.assertNotIn("筛选与下一项辨别试验", result)

    def test_markdown_neutralizes_html_links_autolinks_and_table_breakout(self):
        report = _report(_records(), disclose=True)
        attack = (
            "<script>alert(1)</script> | [外链](javascript:alert(1))\n"
            "![图](https://outside.example/p.png) www.outside.example user@outside.example `反引号`"
        )
        report["records"][0]["artifact"]["purpose"] = attack
        report["records"][4]["proposal"]["claim"]["alternative"] = attack
        report["steps"][4]["id"] = attack
        payload = {"groups": {attack: {"investigation": [report]}}}
        baseline = deepcopy(payload)
        result = markdown(payload)
        self.assertEqual(payload, baseline)
        for active in (
            "<script>",
            "[外链](",
            "![图](",
            "https://",
            "www.outside",
            "user@outside",
            "`反引号`",
        ):
            self.assertNotIn(active, result)
        self.assertIn("&#60;script&#62;", result)
        self.assertIn("&#124;", result)
        self.assertIn("javascript&#58;", result)
        self.assertIn("www&#46;outside", result)


if __name__ == "__main__":
    unittest.main()
