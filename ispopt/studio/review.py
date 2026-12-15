"""Build engineering evidence from the already allowlisted Studio records."""

from collections import defaultdict
from math import isfinite
import re

VERSION = 1
_FIELDS = ("kind", "level", "bits", "signed", "storage", "t", "inputs")
_MATF_GRAPH = "benchmark/matf_arch/README.md#图语言与原版"
_MATF_PROXY = "benchmark/matf_arch/resource.md"
_MATF_ORIGINAL = "benchmark/matf_arch/original.py"
_C_TOKENS = re.compile(r"/\*[\s\S]*?\*/|//[^\n]*|<<|>>|&&|\|\||[*/%&|^?:]")
_OPERATORS = {
    "<<": "shift",
    ">>": "shift",
    "*": "multiply-token",
    "/": "divide-token",
    "%": "remainder-token",
    "&": "bitwise-token",
    "|": "bitwise-token",
    "^": "bitwise-token",
    "?": "conditional-token",
    "&&": "logical-token",
    "||": "logical-token",
}
_PURPOSE_TOPICS = (
    (r"\bpack(?:ed|ing)?\b|打包", "数据打包"),
    (r"\bline (?:buffer|cache|raster)\b|行缓存", "行缓存布局"),
    (r"\bfus(?:e|ed|ing|ion)\b|融合", "算子融合"),
    (r"\b(?:quantiz\w+|bit.width|bit width)\b|位宽|量化", "量化或位宽"),
    (r"\b(?:approximation|approximate|piecewise)\b|近似", "算术近似"),
    (r"\b(?:pyramid|coarse.to.fine|cross.scale)\b|金字塔|跨尺度", "多尺度数据流"),
    (r"\b(?:motion|confidence)\b|运动|置信", "运动或置信"),
    (r"\b(?:divide|division|reciprocal)\b|除法|倒数", "除法或倒数"),
    (r"\b(?:lut|look.up|lookup)\b|查表", "查表"),
    (r"\b(?:border|boundary|phase)\b|边界|相位", "边界或相位"),
)
_MATF_REFERENCE = {
    "module": "MATF 多尺度时域降噪",
    "inputs": [
        {"id": "current", "description": "当前亮度帧", "bitDepth": 10},
        {"id": "reference", "description": "同栅格参考亮度帧", "bitDepth": 10},
    ],
    "outputs": [{"id": "out", "description": "当前时刻原尺寸去噪亮度", "bitDepth": 10}],
    "dataflow": [
        {
            "title": "双帧三层金字塔",
            "description": "两路均以 1/4/6/4/1 五抽头做可分离降采样。14 位无符号水平和存进行缓存，纵向和加 128 后除 256，回到 10 位。",
            "source": _MATF_ORIGINAL,
        },
        {
            "title": "局部运动与切场",
            "description": "各尺度计算双边和局部运动。最粗层双帧归约形成切场控制并广播到三层。",
            "source": _MATF_GRAPH,
        },
        {
            "title": "粗到细历史融合",
            "description": "28 位逐尺度图携带两路 10 位观测和时域权重。上采样用奇偶相位选择权重，历史中间值为 12 位有符号；输出加细层历史后饱和到 0–1023。",
            "source": _MATF_ORIGINAL,
        },
    ],
    "invariants": [
        {
            "title": "采样坐标与边界",
            "description": "尺度尺寸为 ceil(N/2^level)。跨尺度整数移位后，端口偏移在来源坐标系内施加，越界复制边缘像素。",
            "source": _MATF_GRAPH,
        },
        {
            "title": "整数范围和时域响应",
            "description": "图按声明的符号与位宽检查节点值。固定探针覆盖静态参考响应、局部运动与闪光抑制、粗层对输出的作用。",
            "source": _MATF_GRAPH,
        },
        {
            "title": "缓存与归约",
            "description": "行缓存仅支持单个物理栅格消费者，内联计重算，sum 使用 64 位累加。",
            "source": _MATF_PROXY,
        },
        {
            "title": "取整顺序",
            "description": "有符号历史先对绝对值加半个量化步长、整除再恢复符号。粗层历史与细层细节分别取整后相加。",
            "source": _MATF_ORIGINAL,
        },
    ],
}


def case_review(baseline, quality, *, matf=False):
    graph = baseline["graph"] or {}
    nodes = graph.get("nodes", ())
    output = graph.get("output")
    by_id = {node["id"]: node for node in nodes}
    consumers = defaultdict(list)
    levels = defaultdict(list)
    for node in nodes:
        levels[node.get("level")].append(node["id"])
        for port in node["inputs"]:
            if port["source"] is not None:
                consumers[port["source"]].append(node["id"])
    scales = []
    for level, ids in levels.items():
        links = dict.fromkeys(
            port["source"]
            for node in ids
            for port in by_id[node]["inputs"]
            if port["source"] is not None and port["source"] not in ids
        )
        outputs = [
            node
            for node in ids
            if node == output or any(user not in ids for user in consumers[node])
        ]
        scales.append(
            {"level": level, "inputs": list(links), "outputs": outputs, "nodes": ids}
        )
    external = list(dict.fromkeys([*graph.get("externalInputs", ()), *consumers]))
    inputs = [
        {"id": source, "description": None, "bitDepth": None}
        for source in external
        if source not in by_id
    ]
    hotspots = [
        {"node": node["id"], "metrics": node["resources"]}
        for node in nodes
        if node.get("resources")
    ]
    hotspots.sort(
        key=lambda item: item["metrics"].get("replicated_bits", 0), reverse=True
    )
    reference = {}
    if matf:
        reference = dict(_MATF_REFERENCE)
        reference["outputs"] = [
            {**port, "id": output} for port in reference["outputs"] if output
        ]
    return {
        "version": VERSION,
        "module": "本地工作流",
        "inputs": inputs,
        "outputs": [
            {
                "id": output,
                "description": None,
                "bitDepth": by_id.get(output, {}).get("bits"),
            }
        ]
        if output
        else [],
        "scales": scales,
        "dataflow": [],
        "invariants": [],
        "hotspots": hotspots,
        "tool": {
            "name": "MATF LLVM／调度资源代理" if matf else None,
            "version": baseline.get("resourceUnit"),
            "kind": "proxy",
            "source": _MATF_PROXY if matf else "state.baseline.evaluation",
        },
        "scope": {
            "development": {
                "samples": quality["developmentPairs"],
                "unit": quality["sampleUnit"],
                "source": "development",
            },
            "audit": {
                "samples": quality["auditPairs"],
                "unit": quality["sampleUnit"],
                "source": "independent-holdout",
            },
            "hardware": {
                "status": "unrecorded",
                "modeledWidth": 1920 if matf else None,
                "modeledHeight": 1080 if matf else None,
            },
            "synthetic": True if matf else None,
        },
        **reference,
    }


def structure_delta(before, after):
    left, left_bodies = before
    right, right_bodies = after
    if left is None or right is None:
        return None
    previous = {node["id"]: node for node in left["nodes"]}
    current = {node["id"]: node for node in right["nodes"]}
    added = [key for key in current if key not in previous]
    removed = [key for key in previous if key not in current]
    modified = []
    for key, node in current.items():
        old = previous.get(key)
        if old is None:
            continue
        fields = [
            {"field": name, "before": old.get(name), "after": node.get(name)}
            for name in _FIELDS
            if old.get(name) != node.get(name)
        ]
        if left_bodies.get(key) != right_bodies.get(key):
            old_ops = _arithmetic_markers(left_bodies.get(key))
            new_ops = _arithmetic_markers(right_bodies.get(key))
            fields.append(
                {
                    "field": "arithmetic",
                    "before": old_ops,
                    "after": new_ops,
                    "basis": "source-token-families",
                }
            )
        if fields:
            modified.append({"node": key, "fields": fields})
    output = left["output"], right["output"]
    affected = set(added) | {item["node"] for item in modified}
    affected.update(
        node for node in output if node is not None and output[0] != output[1]
    )
    upstream = {right["output"]}
    for node in reversed(right["nodes"]):
        if node["id"] in upstream:
            upstream.update(port["source"] for port in node["inputs"])
    path = []
    for node in right["nodes"]:
        key = node["id"]
        if key in upstream and (
            key in affected
            or any(port["source"] in affected for port in node["inputs"])
        ):
            affected.add(key)
            path.append(key)
    return {
        "added": added,
        "removed": removed,
        "modified": modified,
        "output": {"before": output[0], "after": output[1]}
        if output[0] != output[1]
        else None,
        "affectedOutputPath": path,
        "pathBasis": "declared-graph",
    }


def _arithmetic_markers(body):
    if body is None:
        return None
    return sorted(
        {_OPERATORS[token] for token in _C_TOKENS.findall(body) if token in _OPERATORS}
    )


def _comparison(before, after):
    delta = after - before if before is not None and after is not None else None
    if delta is not None and not isfinite(delta):
        delta = None
    percent = 100 * (delta / before) if delta is not None and before else None
    return {
        "before": before,
        "after": after,
        "delta": delta,
        "percent": percent if percent is not None and isfinite(percent) else None,
    }


def _impact(before, after):
    if before is None:
        return None
    result = {"cost": _comparison(before["cost"], after["cost"])}
    for kind in ("resources", "error"):
        result[kind] = {
            key: _comparison(before[kind].get(key), after[kind].get(key))
            for key in dict.fromkeys((*before[kind], *after[kind]))
        }
    return result


def _validation(row):
    return {
        key: row[key]
        for key in ("passes", "exact", "error", "gates", "margins", "scenes")
    }


def proposal_topics(hypothesis):
    if not isinstance(hypothesis, str):
        return []
    return [
        label
        for pattern, label in _PURPOSE_TOPICS
        if re.search(pattern, hypothesis[:4096], re.IGNORECASE)
    ]


def attempt_review(
    row, parent, baseline, graph, parent_graph, baseline_graph, group, policy
):
    audit = group["audit"] if row["id"] == group["locked"] else None
    if audit:
        reason = audit["reason"] or audit["status"]
        status = (
            "fallback"
            if audit["fallback"]
            else {
                "passed": "retained",
                "failed": "audit_failed",
                "execution_error": "audit_failed",
                "unverified": "audit_unverified",
                "skipped": "audit_unverified",
            }[audit["outcome"]]
        )
    elif row["id"] == group["locked"]:
        status, reason = "locked", "冻结记录选择此项，等待独立验收"
    elif row["category"] in ("reserved", "unknown"):
        status, reason = "pending", row["reason"]
    elif row["passes"] is False or row["category"] in (
        "invalid",
        "quality_failed",
        "duplicate",
        "error",
    ):
        status, reason = "excluded", row["reason"]
    elif (
        row["cost"] is not None
        and baseline["cost"] is not None
        and row["cost"] >= baseline["cost"]
    ):
        status, reason = "excluded", "开发资源代理分未低于原版"
    elif group["locked"] is not None:
        status, reason = "not_selected", "冻结记录指向另一方案"
        winner = next(
            (
                attempt
                for attempt in group["attempts"]
                if attempt["id"] == group["locked"]
            ),
            None,
        )
        if winner is not None:
            if (
                policy == "exact-preferred"
                and row["exact"] is False
                and winner["exact"] is True
            ):
                reason = "精确优先策略保留了达到开发样本逐像素一致的候选"
            elif winner["cost"] is not None and row["cost"] is not None:
                if winner["cost"] < row["cost"]:
                    reason = "冻结候选的开发资源代理分更低"
                elif winner["cost"] == row["cost"]:
                    reason = "开发资源代理分相同，冻结记录选择了另一候选"
    else:
        status, reason = "eligible" if row["passes"] is True else "pending", None
    purpose = row["proposalEvidence"]
    topics = purpose.get("topics", [])
    sensitivity = row.get("memorySensitivity", {})
    baseline_sensitivity = baseline.get("memorySensitivity", {})
    return {
        "version": VERSION,
        "parentId": row["parent"] if row["usableParent"] else None,
        "structure": {
            "parent": structure_delta(parent_graph, graph)
            if parent_graph is not None
            else None,
            "original": structure_delta(baseline_graph, graph),
        },
        "impact": {"parent": _impact(parent, row), "original": _impact(baseline, row)},
        "area": {
            "kind": "proxy",
            "tool": row.get("resourceUnit"),
            "hardwareStatus": "unrecorded",
            "memorySensitivity": {
                key: _comparison(baseline_sensitivity.get(key), sensitivity.get(key))
                for key in dict.fromkeys((*baseline_sensitivity, *sensitivity))
            },
        },
        "purpose": {
            "status": "recorded"
            if purpose["intent"] or purpose["hypothesisRecorded"]
            else "unrecorded",
            "label": purpose["intent"]
            or (f"提案提及{'、'.join(topics)}" if topics else None),
            "topics": topics,
            "source": "planner-slot"
            if purpose["intent"]
            else "hypothesis-topics"
            if topics
            else "hypothesis-presence"
            if purpose["hypothesisRecorded"]
            else None,
        },
        "validation": {
            "development": _validation(row),
            "holdout": {
                **_validation(audit),
                "status": audit["status"],
                "outcome": audit["outcome"],
                "fallback": audit["fallback"],
                "samples": audit["pairs"],
                "unit": audit.get("sampleUnit"),
            }
            if audit
            else None,
            "formal": None,
        },
        "decision": {"status": status, "reason": reason, "policy": policy},
    }
