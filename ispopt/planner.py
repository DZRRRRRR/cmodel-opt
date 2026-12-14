"""One proposal contract, shared by interactive AI, a planner process and offline rules."""

from dataclasses import asdict
import re
from .kernel import CHOICES, Structure

MAX_BATCH = 6


def brief(state, reference):
    return {
        "instruction": (
            "为此 10 位无状态 ISP 门控设计低成本替代结构。分析 reference.h 的有效消费者，"
            "用 probes 和消融解释设计目的。根据已测面积分项与最坏窗口提出可证伪的机制。"
            "优先改善最差场景，提出机理不同的候选。只返回符合 example 的 JSON，不能返回代码或成绩。"
            "parent 必须是 B 或已测 id。不要重复同一结构。可选 tests 最多两个，"
            "每个包含 hypothesis、patch（5x5 整数矩阵）和 predicted（预测原版输出，0..1023）。"
            "没有新方向时返回空 proposals。候选 id 用小写字母开头，只含小写字母、数字、下划线，最长 40。"
        ),
        "reference.h": reference,
        "threshold": state["threshold"],
        "limits": state["limits"],
        "baseline": state["base_area"],
        "probes": state["intent"],
        "ablation_mae": state["ablation"],
        "operators": CHOICES,
        "max_batch": MAX_BATCH,
        "semantics": [
            "窗口是高x宽。输出在内 3x3 四舍五入均值 m 和中心 c 之间二选一。非负统计量 <= 离线校准阈值时选 m。",
            "sad=sum(abs(x-m))，excess=sum(max(0,abs(x-m)-T))，count 统计偏差>T 的点，peak 取最大偏差，range=极差。",
            "centered_energy 仅限 5x5、无 edge 与 guard，已自动验证。其余均按近似路线。",
            "edge 检查上下外行与邻行的差>T*2，one 查中心列，any 任一列，vote 至少三列，mixed 额外检测单列差>5T。触发则透传。",
            "guard 按参考方差公式推导的动作差上界保护。替换参考时只作为待验证假设。",
            "行存储代理仅反映逻辑行位数，20/31/40 bit 每列。只有接入外部工具才能比较额外运算开销。",
        ],
        "example": {
            "proposals": [
                {
                    "id": "wide_test",
                    "parent": "B",
                    "hypothesis": "仅保留中间三行，检查上下外缘是否明显恶化",
                    "structure": asdict(Structure("3x5", "sad")),
                }
            ]
        },
        "round": state["round"] + 1,
        "frontier": frontier(state),
        "history": state["history"],
    }


def validate_batch(batch, state):
    if not isinstance(batch, dict) or set(batch) not in (
        {"proposals"},
        {"proposals", "tests"},
    ):
        raise ValueError("需要含 proposals 及可选 tests 的 JSON 对象")
    tests = batch.get("tests", [])
    if not isinstance(tests, list) or len(tests) > 2:
        raise ValueError("每轮最多两个新探针")
    for test in tests:
        if not isinstance(test, dict) or set(test) != {
            "patch",
            "hypothesis",
            "predicted",
        }:
            raise ValueError("探针需要 patch、hypothesis、predicted")
        p = test["patch"]
        if (
            not isinstance(p, list)
            or len(p) != 5
            or any(not isinstance(row, list) or len(row) != 5 for row in p)
            or any(
                type(x) is not int or not 0 <= x <= 1023
                for x in [test["predicted"], *(x for row in p for x in row)]
            )
            or not isinstance(test["hypothesis"], str)
            or not 1 <= len(test["hypothesis"]) <= 500
        ):
            raise ValueError("探针要求 5×5 10 位整数输入、10 位预测值及假设")
    plans = batch["proposals"]
    if not isinstance(plans, list) or len(plans) > MAX_BATCH:
        raise ValueError(f"每轮最多 {MAX_BATCH} 个提案")
    parents = {"B", *(r["id"] for r in state["history"])}
    used = parents.copy()
    known = {Structure(**r["structure"]) for r in state["history"]}
    accepted, skipped = [], []
    for plan in plans:
        if not isinstance(plan, dict) or set(plan) != {
            "id",
            "parent",
            "hypothesis",
            "structure",
        }:
            raise ValueError("提案字段必须是 id, parent, hypothesis, structure")
        key = plan["id"]
        if (
            not isinstance(key, str)
            or not re.fullmatch("[a-z][a-z0-9_]{0,39}", key)
            or key in used
            or key == "reference"
        ):
            raise ValueError(f"重复或不合法的候选 id {key!r}")
        used.add(key)
        if not isinstance(plan["parent"], str) or plan["parent"] not in parents:
            raise ValueError("父版本必须来自上轮或更早的历史")
        note = plan["hypothesis"]
        if not isinstance(note, str) or not note.strip() or len(note) > 500:
            raise ValueError("请提供 1 到 500 字的假设")
        try:
            spec = Structure(**plan["structure"])
        except TypeError as exc:
            raise ValueError(f"结构不合法 {exc}") from exc
        if spec in known:
            skipped.append(key)
        else:
            accepted.append(dict(plan, structure=asdict(spec)))
            known.add(spec)
    return accepted, skipped


def frontier(state):
    def costs(row):
        m = row["dev"]
        return (
            row["area"]["total"],
            m["mae"],
            max(m["max"], row["probe_max"]),
            m["p99"],
        )

    eligible = [r for r in state["history"] if r["status"] == "eligible"]
    result = []
    for row in sorted(eligible, key=costs):
        if not any(
            costs(other) != costs(row)
            and all(x <= y for x, y in zip(costs(other), costs(row)))
            for other in eligible
        ):
            result.append(row["id"])
    return result


def offline(state):
    """Small interpretable fallback. Never presented as a model inference."""
    rows = [r for r in state["history"] if r["track"] == "Q"]
    by_spec = {Structure(**r["structure"]): r for r in rows}
    suggestions = []
    ids = {r["id"] for r in state["history"]}

    def add(spec, note, parent="B"):
        if spec in by_spec or any(s["structure"] == asdict(spec) for s in suggestions):
            return
        key = "r%d_%d" % (state["round"] + 1, len(suggestions) + 1)
        while key in ids:
            key += "_"
        suggestions.append(
            {"id": key, "parent": parent, "hypothesis": note, "structure": asdict(spec)}
        )

    if not rows:
        add(Structure("3x3", "sad"), "复用已有均值，测试内窗绝对偏差能否保留门控。")
        add(
            Structure("5x5", "excess"),
            "保留全窗，用超阈偏差替换平方和，分离统计量与视野的影响。",
        )
        add(Structure("5x5", "range"), "用极差检测变化，检查脉冲与噪声误触发。")
    else:
        for s, r in by_spec.items():
            if r["round"] != state["round"]:
                continue
            metrics = r.get("dev", {})
            scenes = metrics.get("scenes", {})
            parent = r["id"]
            if s.window == "3x3" and scenes.get("outer_x", 0) > metrics.get("mae", 0):
                add(
                    Structure("3x5", s.metric),
                    "左右外缘损失高，保留三行同时补充两侧信息。",
                    parent,
                )
                continue
            if (
                s.window != "5x5"
                and s.edge == "none"
                and (
                    not metrics
                    or scenes.get("outer_y", 0) > metrics["mae"]
                    or r["probe_max"]
                )
            ):
                add(
                    Structure("3x5", s.metric, "vote"),
                    "外行误判，延迟一行多数表决标记恢复上下文。",
                    parent,
                )
                add(
                    Structure("3x5", s.metric, "any"),
                    "对照实验，检查单列触发能否保住稀疏角点。",
                    parent,
                )
            elif s.edge != "none" and metrics and not s.guard:
                w = metrics["witness"]
                if w["gold"] == w["center"] and metrics["max"] > state["smooth_bound"]:
                    add(
                        Structure(s.window, s.metric, s.edge, True),
                        "原版透传而候选误平滑，检验动作差上界保护。",
                        parent,
                    )
                if max(scenes, key=scenes.get, default="") == "impulse":
                    add(
                        Structure(s.window, "excess", s.edge, True),
                        "脉冲最差，测试超阈偏差和保护条件的组合。",
                        parent,
                    )
                if r["probe_max"]:
                    add(
                        Structure(s.window, s.metric, "mixed", True),
                        "投票漏判角点，补充强变化检测并保护大动作差。",
                        parent,
                    )
    return {"proposals": suggestions[:MAX_BATCH]}
