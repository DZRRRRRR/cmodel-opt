"""Versioned proposal and decision graph for the offline Studio."""

from collections import Counter, defaultdict, deque
from math import isfinite

VERSION = 1
NODE_KINDS = frozenset(("baseline", "attempt", "lock", "audit", "retained", "event"))
EDGE_KINDS = frozenset(("parent", "decision", "feedback"))
_ACTIONS = {
    "add_node": "新增节点",
    "insert_node": "新增节点",
    "replace_node": "替换节点",
    "remove_node": "移除节点",
    "patch_node": "修改节点",
    "connect": "调整连接",
    "set_output": "调整输出",
}
_LANES = {
    "exact": "保持样本逐像素一致",
    "bounded": "利用画质余量搜索更低成本",
    "repair": "修复低分候选的门槛失败",
    "pivot": "在重复失败后换路",
    "structural": "试验不同的结构机制",
    "anchor": "沿已验证父方案做局部精确优化",
    "explore": "独立探索另一种机制",
    "refactor": "重构相连的生产与消费链",
    "reinvent": "从目标行为推导新的计算或表示",
}
_LANE_TAGS = {
    "exact": "精确路线",
    "bounded": "画质余量路线",
    "repair": "失败修复路线",
    "pivot": "换路探索",
    "structural": "结构探索路线",
    "anchor": "局部精确路线",
    "explore": "独立探索路线",
    "refactor": "链路重构路线",
    "reinvent": "机制重设计路线",
}
_STORAGE_TAGS = {"line": "行缓存", "frame": "帧缓存", "inline": "内联"}
_PUBLIC_NODE_LABELS = {
    "coarse_difference": "粗层差分",
    "current_window": "当前帧窗口",
    "reference_window": "参考帧窗口",
    "frame_window": "帧窗口",
    "pair_window_1": "成对窗口",
    "pair_window_2": "成对窗口",
    "fine_pair": "细层配对",
    "history_0": "细层历史",
    "history_1": "中层历史",
    "history_2": "粗层历史",
}


def proposal_evidence(row, parent_changes, slot_plan):
    """Translate recorded structured operations and assigned lane; keep no free text."""
    proposal = row.get("proposal")
    proposal = proposal if isinstance(proposal, dict) else {}
    edits = proposal.get("edits")
    actions = []
    if isinstance(edits, list):
        actions = list(
            dict.fromkeys(
                _ACTIONS[edit["op"]]
                for edit in edits
                if isinstance(edit, dict)
                and isinstance(edit.get("op"), str)
                and edit["op"] in _ACTIONS
            )
        )
    if parent_changes is not None:
        for key, label in (
            ("added", "新增节点"),
            ("removed", "移除节点"),
            ("modified", "修改节点"),
            ("outputChanged", "调整输出"),
        ):
            if parent_changes[key] and label not in actions:
                actions.append(label)
    if not actions and isinstance(proposal.get("graph"), dict):
        actions.append("提交完整图")
    submitted = proposal.get("hypothesis", row.get("hypothesis"))
    lane = slot_plan.get("lane")
    intent = _LANES.get(lane) if isinstance(lane, str) else None
    return {
        "actions": actions,
        "intent": intent,
        "laneTag": _LANE_TAGS.get(lane) if isinstance(lane, str) else None,
        "hypothesisRecorded": isinstance(submitted, str) and bool(submitted.strip()),
    }


def _detail(label, value):
    return {"label": label, "value": value}


def _delta(value, baseline):
    if value is not None and baseline is not None:
        return value - baseline
    return None


def _quality_evidence(record):
    evidence = [_detail(key.upper(), value) for key, value in record["error"].items()]
    for gate in record["gates"]:
        label = gate["measure"]
        if "observed" in gate:
            evidence.append(_detail(label, gate["observed"]))
        if "limit" in gate:
            evidence.append(_detail(f"{label} · 门槛", gate["limit"]))
    for point in record.get("counterexamples", ()):
        if "error" in point:
            evidence.append(_detail(f"{point['scene']} · 反例误差", point["error"]))
    return evidence


def _affected_graph(row):
    return {node["id"]: node for node in (row["graph"] or {}).get("nodes", ())}


def _short_title(row, actions):
    changes = row["parentChanges"] or row["changes"]
    if changes:
        added = changes["added"]
        if added:
            labels = list(
                dict.fromkeys(
                    _PUBLIC_NODE_LABELS[key]
                    for key in added
                    if key in _PUBLIC_NODE_LABELS
                )
            )
            if labels:
                return "新增" + "与".join(labels[:2])
            graph = _affected_graph(row)
            storage = {graph.get(node, {}).get("storage") for node in added}
            kind = (
                _STORAGE_TAGS.get(next(iter(storage)), "计算")
                if len(storage) == 1
                else "计算"
            )
            count = f" {len(added)} 个" if len(added) > 1 else ""
            return f"新增{count}{kind}节点"
        if changes["removed"]:
            count = len(changes["removed"])
            return f"移除 {count} 个计算节点"
        if changes["outputChanged"]:
            return "调整计算图输出"
        modified = changes["modifiedFields"]
        if modified:
            # Prefer fields that convey more than a generic node modification.
            for field in (
                "存储",
                "位宽",
                "处理尺度",
                "符号",
                "输入连接",
                "计算表达式",
                "节点类型",
                "核参数 t",
            ):
                node = next(
                    (node for node, fields in modified.items() if field in fields), None
                )
                if node is not None:
                    return f"调整节点{field}"
        return "图指纹重复" if row["category"] == "duplicate" else "计算图无可见改动"
    if row["category"] in ("exact", "bounded") and row["graph"] is None:
        return "无可视化结构"
    return row["reason"] or next(iter(actions), "查看开发记录")


def _title_facts(row):
    changes = row["parentChanges"] or row["changes"]
    if changes is None:
        return []
    graph = _affected_graph(row)
    measured = []
    structural = []
    for node, fields in changes["modifiedFields"].items():
        current = graph[node]
        level = current.get("level")
        subject = f"尺度 {level} 节点" if level is not None else f"节点 {node}"
        if "位宽" in fields and "bits" in current:
            measured.append(f"{subject}位宽 {current['bits']} 位")
        if "输入连接" in fields:
            measured.append(f"{subject}接入 {len(current['inputs'])} 个端口")
        if "存储" in fields and current.get("storage") in _STORAGE_TAGS:
            measured.append(f"{subject}改用{_STORAGE_TAGS[current['storage']]}")
        structural.extend(f"调整 {node} 的{field}" for field in fields)
    return list(dict.fromkeys(measured + structural))


def _disambiguate_titles(nodes, attempts):
    by_round_and_title = defaultdict(list)
    for node in nodes:
        if node["kind"] == "attempt" and node["round"] is not None:
            by_round_and_title[node["round"], node["shortTitle"]].append(node)
    for batch in by_round_and_title.values():
        if len(batch) < 2:
            continue
        facts = {node["id"]: _title_facts(attempts[node["id"]]) for node in batch}
        counts = Counter(fact for titles in facts.values() for fact in titles)
        for node in batch:
            row = attempts[node["id"]]
            suffix = next(
                (fact for fact in facts[node["id"]] if counts[fact] == 1),
                row["proposalEvidence"]["laneTag"],
            )
            if suffix:
                node["shortQualifier"] = suffix


def _attempt_node(row, parent, baseline):
    index = row["round"]
    cost = row["cost"]
    parent_cost = parent["cost"] if parent else None
    deltas = {
        "parent": _delta(cost, parent_cost),
        "original": _delta(cost, baseline["cost"]),
    }
    intent = row["proposalEvidence"].get("intent")
    actions = row["proposalEvidence"]["actions"]
    changes = row.get("parentChanges")
    observed_changes = [
        f"{label} {len(changes[key])} 项"
        for key, label in (("added", "新增"), ("modified", "修改"), ("removed", "移除"))
        if changes and changes[key]
    ]
    if changes and changes["outputChanged"]:
        observed_changes.append("切换输出")
    summary = (
        "、".join(observed_changes or actions)
        or row["reason"]
        or "台账只保存了提交状态"
    )
    details = [
        _detail("轮次", index),
        _detail("槽位", row["slot"]),
        _detail("记录父方案", row["parent"]),
        _detail("相对父方案的评分变化", deltas["parent"]),
        _detail("相对原版的评分变化", deltas["original"]),
    ]
    if row["graph"] is not None:
        count = len(row["graph"]["nodes"])
        details.append(_detail("方案计算图节点数", count))
        for reference, label in ((parent, "相对父方案"), (baseline, "相对原版")):
            if reference is not None and reference["graph"] is not None:
                details.append(
                    _detail(
                        f"{label}的节点数变化", count - len(reference["graph"]["nodes"])
                    )
                )
    for key, label in (
        ("logic", "逻辑"),
        ("memory", "存储"),
        ("routing", "连线"),
        ("traffic", "访存"),
    ):
        if key in row["resources"]:
            details.append(_detail(f"{label}代理分", row["resources"][key]))
    if changes:
        for key, label in (
            ("added", "新增节点"),
            ("removed", "移除节点"),
            ("modified", "修改节点"),
        ):
            if changes[key]:
                details.append(_detail(label, "、".join(changes[key])))
        for node_id, fields in changes["modifiedFields"].items():
            details.append(_detail(node_id, "、".join(fields)))
    evidence = []
    if intent:
        evidence.append(_detail("规划实验意图", intent))
    if row["proposalEvidence"]["hypothesisRecorded"]:
        evidence.append(_detail("提交假设", "台账已记录；原文留在本机"))
    if row["reason"]:
        evidence.append(_detail("开发评测状态", row["reason"]))
    if row["parent"] is not None and parent is None:
        evidence.append(_detail("谱系状态", "无法核对记录的父方案"))
    evidence.extend(_quality_evidence(row))
    return {
        "id": row["id"],
        "kind": "attempt",
        "title": row["id"],
        "shortTitle": _short_title(row, actions),
        "attemptId": row["id"],
        "round": index,
        "slot": row["slot"],
        "parent": row["parent"],
        "column": index,
        "summary": summary,
        "status": row["category"],
        "cost": cost,
        "costDelta": deltas,
        "actions": actions,
        "changes": changes,
        "details": [item for item in details if item["value"] is not None],
        "evidence": evidence,
    }


def build_evolution(group, baseline):
    root = {
        "id": "original",
        "kind": "baseline",
        "title": "原版",
        "column": 0,
        "cost": baseline["cost"],
        "status": "baseline",
        "summary": "原版开发评测基准",
        "evidence": _quality_evidence(baseline),
    }
    nodes = [root]
    edges = []
    accepted = {"original": baseline}
    max_column = 0
    for row in group["attempts"]:
        parent_id = row["parent"]
        parent = accepted.get(parent_id) if row["usableParent"] else None
        node = _attempt_node(row, parent, baseline)
        nodes.append(node)
        if node["column"] is None:
            node["column"] = max_column + 1
        max_column = max(max_column, node["column"])
        if parent is not None:
            edges.append(
                {
                    "source": parent_id,
                    "target": row["id"],
                    "kind": "parent",
                    "label": "基于父方案",
                }
            )
        duplicate = row.get("duplicateOf")
        if duplicate in accepted:
            edges.append(
                {
                    "source": duplicate,
                    "target": row["id"],
                    "kind": "feedback",
                    "label": "重复指纹",
                    "evidence": "台账记录的重复对象",
                }
            )
        feedback = row["proposalEvidence"].get("feedback")
        if feedback:
            source = feedback["source"]
            earlier = accepted.get(source)
            if earlier is not None and (
                source == "original"
                or (
                    type(earlier["round"]) is int
                    and type(row["round"]) is int
                    and earlier["round"] < row["round"]
                )
            ):
                if source == duplicate:
                    edges[-1]["label"] = "槽位规划与重复指纹"
                    edges[-1]["evidence"] += f" · {feedback['evidence']}"
                else:
                    edges.append(
                        {
                            "source": source,
                            "target": row["id"],
                            "kind": "feedback",
                            "label": "槽位规划",
                            "evidence": feedback["evidence"],
                        }
                    )
        accepted[row["id"]] = row
    _disambiguate_titles(nodes, accepted)

    locked = group.get("locked")
    if locked in accepted:
        nodes.append(
            {
                "id": "lock",
                "kind": "lock",
                "title": "锁定",
                "column": max_column + 1,
                "attemptId": locked,
                "cost": accepted[locked]["cost"],
                "summary": f"冻结唯一方案 {locked}",
                "evidence": _quality_evidence(accepted[locked]),
            }
        )
        edges.append(
            {
                "source": locked,
                "target": "lock",
                "kind": "decision",
                "label": "选择并锁定",
            }
        )
        audit = group.get("audit")
        if audit is not None:
            retained = group.get("retained")
            fallback = audit["fallback"]
            nodes.append(
                {
                    "id": "audit",
                    "kind": "audit",
                    "title": "独立验收",
                    "column": max_column + 2,
                    "status": audit["status"],
                    "attemptId": locked,
                    "cost": audit["cost"],
                    "summary": audit["reason"]
                    or ("验收后回退" if fallback else "已完成独立验收"),
                    "evidence": [
                        *(
                            [_detail("验收样本数", audit["pairs"])]
                            if audit["pairs"] is not None
                            else []
                        ),
                        *(
                            [_detail("最终保留", retained)]
                            if retained is not None
                            else []
                        ),
                        *_quality_evidence(audit),
                    ],
                }
            )
            edges.append(
                {
                    "source": "lock",
                    "target": "audit",
                    "kind": "decision",
                    "label": "按锁定项验收",
                }
            )
            if retained in accepted:
                nodes.append(
                    {
                        "id": "retained",
                        "kind": "retained",
                        "title": "最终保留",
                        "status": "fallback"
                        if fallback
                        else (
                            "retained" if audit["outcome"] == "passed" else "unverified"
                        ),
                        "column": max_column + 3,
                        "attemptId": retained,
                        "cost": group["retainedCost"],
                        "summary": f"保留 {retained}",
                        "details": [
                            _detail(
                                "相对原版的评分变化",
                                _delta(group["retainedCost"], baseline["cost"]),
                            ),
                        ],
                    }
                )
                edges.append(
                    {
                        "source": "audit",
                        "target": "retained",
                        "kind": "decision",
                        "label": "回退原版" if fallback else "记录保留项",
                    }
                )
    graph = {"version": VERSION, "nodes": nodes, "edges": edges}
    validate_evolution(graph)
    return graph


def validate_evolution(graph, *, group=None):
    """Reject malformed topology before it enters a portable dataset."""
    if (
        not isinstance(graph, dict)
        or type(graph.get("version")) is not int
        or graph["version"] != VERSION
    ):
        raise ValueError("unsupported proposal graph version")
    nodes, edges = graph.get("nodes"), graph.get("edges")
    if not isinstance(nodes, list) or not nodes or not isinstance(edges, list):
        raise ValueError("proposal graph requires nodes and edges")
    by_id = {}
    for node in nodes:
        if not isinstance(node, dict):
            raise ValueError("invalid proposal graph node")
        key = node.get("id")
        kind = node.get("kind")
        if (
            not isinstance(key, str)
            or not key
            or key in by_id
            or not isinstance(kind, str)
            or kind not in NODE_KINDS
            or type(node.get("column")) is not int
            or node["column"] < 0
            or not isinstance(node.get("title"), str)
            or not isinstance(node.get("summary"), str)
        ):
            raise ValueError("invalid or repeated proposal graph node")
        for field in ("cost", "round", "slot"):
            value = node.get(field)
            if value is not None and (
                type(value) not in (int, float) or not isfinite(value)
            ):
                raise ValueError("proposal graph requires finite numeric values")
        if kind == "attempt" and node.get("attemptId") != key:
            raise ValueError("proposal node must reference its own attempt ID")
        by_id[key] = node
    if (
        "original" not in by_id
        or by_id["original"]["kind"] != "baseline"
        or by_id["original"]["column"] != 0
    ):
        raise ValueError("proposal graph requires the original baseline")
    for node in nodes:
        kind = node["kind"]
        if kind == "baseline" and node["id"] != "original":
            raise ValueError("proposal graph requires a single baseline")
        if kind in ("lock", "audit", "retained"):
            attempt = node.get("attemptId")
            if (
                not isinstance(attempt, str)
                or attempt not in by_id
                or by_id[attempt]["kind"] not in ("baseline", "attempt")
            ):
                raise ValueError(
                    "proposal graph decision must reference a candidate or original"
                )
    adjacency = defaultdict(list)
    degree = dict.fromkeys(by_id, 0)
    seen = set()
    for edge in edges:
        if not isinstance(edge, dict):
            raise ValueError("invalid proposal graph edge")
        source, target, kind = (
            edge.get(field) for field in ("source", "target", "kind")
        )
        if not all(isinstance(item, str) for item in (source, target, kind)):
            raise ValueError("malformed proposal graph edge")
        key = source, target, kind
        if (
            source not in by_id
            or target not in by_id
            or source == target
            or kind not in EDGE_KINDS
            or key in seen
        ):
            raise ValueError("invalid proposal graph edge")
        left, right = by_id[source], by_id[target]
        roles = left["kind"], right["kind"]
        if not isinstance(edge.get("label"), str) or not edge["label"]:
            raise ValueError("proposal graph edge needs a label")
        if kind == "parent":
            if (
                roles not in (("baseline", "attempt"), ("attempt", "attempt"))
                or right.get("parent") != source
            ):
                raise ValueError(
                    "proposal graph parent does not match the recorded parent"
                )
            if left["kind"] == "attempt":
                earlier, later = left.get("round"), right.get("round")
                if (
                    type(earlier) is not int
                    or type(later) is not int
                    or earlier >= later
                ):
                    raise ValueError("a parent attempt must come from an earlier round")
        elif kind == "decision":
            if roles not in (
                ("baseline", "lock"),
                ("attempt", "lock"),
                ("lock", "audit"),
                ("audit", "retained"),
            ):
                raise ValueError("invalid proposal graph decision transition")
        elif not isinstance(edge.get("evidence"), str) or not edge["evidence"].strip():
            raise ValueError("proposal graph feedback needs recorded evidence")
        seen.add(key)
        adjacency[source].append(target)
        degree[target] += 1
    queue = deque(node for node in degree if degree[node] == 0)
    while queue:
        node = queue.popleft()
        for target in adjacency[node]:
            degree[target] -= 1
            if degree[target] == 0:
                queue.append(target)
        del degree[node]
    if degree:
        raise ValueError("proposal graph contains a cycle")
    if group is not None:
        _validate_evolution_binding(by_id, seen, group)


def _validate_evolution_binding(nodes, edges, group):
    """Bind a delivery graph to the independently checked Studio ledger group."""
    expected = {"original", "lock", "audit", "retained"}
    attempt_ids = {row["id"] for row in group["attempts"]}
    if set(nodes) != expected | attempt_ids:
        raise ValueError("proposal graph omits or invents candidate or decision nodes")
    parent_edges = set()
    for row in group["attempts"]:
        key = row["id"]
        node = nodes[key]
        if (
            node["kind"] != "attempt"
            or any(
                node.get(field) != row[field]
                for field in ("round", "slot", "cost", "parent")
            )
            or node.get("status") != row["category"]
        ):
            raise ValueError("proposal graph candidate differs from the ledger")
        if row["usableParent"]:
            parent_edges.add((row["parent"], key, "parent"))
    recorded_parent_edges = {edge for edge in edges if edge[2] == "parent"}
    if parent_edges != recorded_parent_edges:
        raise ValueError("proposal graph lineage differs from the recorded parents")
    lock, audit, retained = nodes["lock"], nodes["audit"], nodes["retained"]
    for key, node, attempt_id in (
        ("lock", lock, group["locked"]),
        ("audit", audit, group["locked"]),
        ("retained", retained, group["retained"]),
    ):
        if node["kind"] != key or node["attemptId"] != attempt_id:
            raise ValueError("proposal graph decision differs from the ledger")
    recorded_decisions = {edge for edge in edges if edge[2] == "decision"}
    audit_record = group["audit"]
    retained_status = (
        "fallback"
        if audit_record["fallback"]
        else "retained"
        if audit_record["outcome"] == "passed"
        else "unverified"
    )
    if (
        recorded_decisions
        != {
            (group["locked"], "lock", "decision"),
            ("lock", "audit", "decision"),
            ("audit", "retained", "decision"),
        }
        or lock.get("cost") != nodes[group["locked"]].get("cost")
        or audit.get("cost") != audit_record["cost"]
        or audit.get("status") != audit_record["status"]
        or retained.get("cost") != group["retainedCost"]
        or retained.get("status") != retained_status
    ):
        raise ValueError("proposal graph lacks the recorded decision chain")
