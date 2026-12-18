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


class ResearchNotebookTests(unittest.TestCase):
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
