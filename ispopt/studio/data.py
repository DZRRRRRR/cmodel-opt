"""Extract an allowlisted view from completed archives and local ledgers."""

import json
from hashlib import sha256
import math
import re
from pathlib import Path

from .evolution import build_evolution, proposal_evidence
from .research import group_research
from .review import attempt_review, case_review, proposal_topics
from ispopt.workflow.acceptance import classify_acceptance, positive_samples

_ARCHIVE = Path(__file__).resolve().parents[2] / "benchmark/results/explore_ab"
_STAGES = {
    "A": ("发布版闭环", "released"),
    "B": ("改进规划器 B", "planner-b"),
    "C": ("改进规划器 C", "planner-c"),
}
_SCENES = (
    "read_noise",
    "static_texture",
    "translation",
    "reveal",
    "local_motion",
    "flash",
    "scene_cut",
    "border",
)
_LABELS = {
    "read_noise": "读出噪声",
    "static_texture": "静态纹理",
    "translation": "平移",
    "reveal": "遮挡揭示",
    "local_motion": "局部运动",
    "flash": "闪光",
    "scene_cut": "切换场景",
    "border": "边界",
}
_ERROR = ("mae", "p99", "max")
_RESOURCE = (
    "logic",
    "memory",
    "routing",
    "traffic",
    "cycle_budget",
    "lanes",
    "cycles_per_frame_proxy",
    "peak_logical_cache_bits",
    "peak_replicated_cache_bits",
    "read_bits_per_frame_proxy",
    "write_bits_per_frame_proxy",
)
_NODE_RESOURCE = (
    "weighted_logic_per_lane",
    "points",
    "pipeline_fill_proxy",
    "logical_bits",
    "replicated_bits",
    "copies",
    "rows",
    "width",
    "word_bits",
)
_CATEGORY = {
    "invalid": "图或提交格式无效",
    "duplicate": "图指纹重复",
    "error": "编译或开发评测异常",
    "quality_failed": "未通过开发画质门槛",
    "reserved": "等待开发评测",
    "exact": "开发样本逐像素一致",
    "bounded": "开发画质通过，存在像素差异",
}
_ID = re.compile(r"(?:original|c[0-9]{1,8})\Z")
_GROUP = re.compile(r"(?:single|system|direct)-?[0-9]{1,8}\Z")
_PUBLIC_TOKEN = re.compile(r"[a-zA-Z_][a-zA-Z0-9_.-]{0,79}\Z")
_ENUMS = {
    "kind": ("map", "sum", "scalar"),
    "storage": ("frame", "line", "inline"),
}
_PARAMETERS = ("kind", "level", "bits", "signed", "storage", "t", "inputs")
_DIFF_LABELS = {
    "kind": "节点类型",
    "level": "处理尺度",
    "bits": "位宽",
    "signed": "符号",
    "storage": "存储",
    "t": "核参数 t",
    "inputs": "输入连接",
    "body": "计算表达式",
}


def _obj(value):
    return value if isinstance(value, dict) else {}


def _items(value):
    return value if isinstance(value, list) else []


def _read(path):
    with path.open(encoding="utf-8") as stream:
        result = json.load(stream)
    if not isinstance(result, dict):
        raise ValueError(f"{path.name} must contain a JSON object")
    return result


def _enum(value, choices):
    return value if isinstance(value, str) and value in choices else None


def _number(value):
    if type(value) is int and abs(value) <= 2**53 - 1:
        return value
    if type(value) is float and math.isfinite(value):
        return value
    return None


def _position(value):
    return value if type(value) is int and 0 < value <= 2**53 - 1 else None


def _numbers(data, fields):
    return {
        key: value
        for key in fields
        if (value := _number(_obj(data).get(key))) is not None
    }


def _identifier(value, pattern):
    return value if isinstance(value, str) and pattern.fullmatch(value) else None


def _diagnostics(evaluation):
    return _obj(_obj(evaluation).get("diagnostics"))


def _resources(evaluation):
    diagnostics = _diagnostics(evaluation)
    resource = _obj(diagnostics.get("resource"))
    return _numbers(
        {
            **resource,
            **_obj(resource.get("components")),
            **_obj(diagnostics.get("resource_components")),
        },
        _RESOURCE,
    )


def _bool(value):
    return value if type(value) is bool else None


def _failure_reason(row):
    category = _enum(row.get("category"), _CATEGORY)
    reason = row.get("reason")
    if isinstance(reason, str):
        for fragment, label in (
            ("graph sources must be declared earlier", "图引用了未在前序声明的节点"),
            ("outside declared sample range", "节点输出超出所声明的数值范围"),
            ("missing candidate", "候选槽位没有提交"),
        ):
            if fragment in reason:
                return label
    return _CATEGORY.get(category)


class Names:
    def __init__(self, public):
        self.public = public
        self.nodes = {}
        self.scenes = {}

    def node(self, key):
        name, occurrence = key
        if self.public and _identifier(name, _PUBLIC_TOKEN):
            return f"{name}#{occurrence}" if occurrence > 1 else name
        if key not in self.nodes:
            self.nodes[key] = f"n{len(self.nodes) + 1}"
        return self.nodes[key]

    def scene(self, name):
        if self.public and name in _SCENES:
            return name
        if name not in self.scenes:
            self.scenes[name] = f"scene-{len(self.scenes) + 1}"
        return self.scenes[name]


def _node_resources(evaluation, key):
    resource = _obj(_diagnostics(evaluation).get("resource"))
    return _numbers(
        {
            **_obj(_obj(resource.get("stages")).get(key)),
            **_obj(_obj(resource.get("caches")).get(key)),
        },
        _NODE_RESOURCE,
    )


def _graph(raw, evaluation, names, *, objective=None):
    raw = _obj(raw)
    nodes = _items(raw.get("nodes"))
    if not nodes:
        return None, {}
    rendered = []
    seen = {}
    bodies = {}
    declared = _obj(_obj(objective).get("graph")).get("input_frames")
    legacy_inputs = ("current", "reference")
    if isinstance(declared, list):
        sources = {
            value: value if value in legacy_inputs else f"input/{index}"
            for index, value in enumerate(declared, 1)
            if isinstance(value, str) and value
        }
    else:
        sources = {value: value for value in legacy_inputs}
    external = list(sources.values())
    for index, row in enumerate(nodes, 1):
        row = _obj(row)
        name = row.get("id")
        if not isinstance(name, str):
            name = f"\0{index}"
        seen[name] = seen.get(name, 0) + 1
        node_id = names.node((name, seen[name]))
        inputs = []
        for value in _items(row.get("inputs")):
            port = {"source": value} if isinstance(value, str) else _obj(value)
            source = port.get("source")
            if isinstance(source, str):
                # Order matters. For a repeated name, the latest earlier node is the
                # only upstream occurrence inferred from the ordered port reference.
                source = sources.get(source)
            else:
                source = None
            inputs.append({"source": source, **_numbers(port, ("dx", "dy"))})
            coordinate = _enum(port.get("coord"), ("phase_x", "phase_y", "pixels"))
            if coordinate is not None:
                inputs[-1].update(coord=coordinate, **_numbers(port, ("mod", "level")))
        node = {
            "id": node_id,
            **{
                field: row[field]
                for field, values in _ENUMS.items()
                if row.get(field) in values
            },
            **_numbers(row, ("level", "bits", "t")),
            "inputs": inputs,
        }
        if type(row.get("signed")) is bool:
            node["signed"] = row["signed"]
        resource = _node_resources(evaluation, name)
        if resource:
            node["resources"] = resource
        rendered.append(node)
        sources[name] = node_id
        if isinstance(row.get("body"), str):
            bodies[node_id] = row["body"]
    output = raw.get("output")
    return {
        "output": sources.get(output) if isinstance(output, str) else None,
        "nodes": rendered,
        **({"externalInputs": external} if isinstance(declared, list) else {}),
    }, bodies


def _diff(before, after, annotate=False):
    left, left_bodies = before
    right, right_bodies = after
    if left is None or right is None:
        return None
    previous = {row["id"]: row for row in left["nodes"]}
    new_ids = {row["id"] for row in right["nodes"]}
    result = {
        "added": [],
        "removed": [key for key in previous if key not in new_ids],
        "modified": [],
        "outputChanged": left["output"] != right["output"],
        "modifiedFields": {},
    }
    for node in right["nodes"]:
        node_id = node["id"]
        old = previous.get(node_id)
        changes = []
        if old is None:
            result["added"].append(node_id)
            changes.append({"field": "node", "before": None, "after": "新增节点"})
        else:
            for field in _PARAMETERS:
                if old.get(field) != node.get(field):
                    changes.append(
                        {
                            "field": field,
                            "before": old.get(field),
                            "after": node.get(field),
                        }
                    )
            if left_bodies.get(node_id) != right_bodies.get(node_id):
                changes.append(
                    {"field": "body", "before": "原表达式", "after": "表达式已修改"}
                )
            if changes:
                result["modified"].append(node_id)
                result["modifiedFields"][node_id] = [
                    _DIFF_LABELS[change["field"]] for change in changes
                ]
        if annotate and changes:
            node.update(changed=True, diff=changes)
    if annotate:
        right["removed"] = result["removed"]
    return result


def _gates(rows, names):
    results = []
    for index, item in enumerate(_items(rows), 1):
        item = _obj(item)
        measure = item.get("measure")
        scope = item.get("scope")
        values = _numbers(item, ("limit", "observed", "margin"))
        if not values:
            continue
        values["measure"] = (
            _identifier(measure, _PUBLIC_TOKEN) if names.public else None
        ) or f"门槛 {index}"
        direction = _enum(item.get("direction"), ("min", "max"))
        if direction:
            values["direction"] = direction
        if scope == "overall":
            values["scope"] = "overall"
        elif isinstance(scope, str) and (not names.public or scope in _SCENES):
            values["scope"] = names.scene(scope)
        results.append(values)
    return results


def _metrics(evaluation, names):
    evaluation = _obj(evaluation)
    diagnostics = _diagnostics(evaluation)
    scenes = []
    for label, row in _obj(diagnostics.get("scene_metrics")).items():
        if label == "overall":
            continue
        mapping = _obj(row)
        errors = _numbers(
            {k: mapping.get(f"vs_original_{k}", mapping.get(k)) for k in _ERROR}, _ERROR
        )
        if errors:
            scenes.append({"id": names.scene(label), **errors})
    metrics = {
        "cost": _number(evaluation.get("cost")),
        "passes": _bool(evaluation.get("passes")),
        "exact": _bool(evaluation.get("exact")),
        "error": _numbers(evaluation.get("error"), _ERROR),
        "resources": _resources(evaluation),
        "scenes": scenes,
        "gates": _gates(diagnostics.get("quality_failures"), names),
        "margins": _gates(diagnostics.get("quality_margins"), names),
    }
    resource = _obj(diagnostics.get("resource"))
    sensitivity = _numbers(
        resource.get("memory_sensitivity"), ("1024", "4096", "16384")
    )
    if sensitivity:
        metrics["memorySensitivity"] = sensitivity
    unit = _enum(resource.get("unit"), ("matf_arch_llvm_schedule_proxy_v1",))
    if unit:
        metrics["resourceUnit"] = unit
    if names.public:
        points = []
        for item in _items(diagnostics.get("counterexamples"))[:3]:
            item = _obj(item)
            if item.get("scene") in _SCENES:
                points.append({"scene": item["scene"], **_numbers(item, ("error",))})
        if points:
            metrics["counterexamples"] = points
    return metrics


def _baseline(state, names):
    raw = _obj(state.get("baseline"))
    evaluation = raw.get("evaluation")
    graph = _graph(
        raw.get("graph"), evaluation, names, objective=state.get("objective")
    )
    return {**_metrics(evaluation, names), "graph": graph[0]}, graph


def _rounds(state, labels, public):
    rounds = []
    for raw in _items(state.get("rounds")):
        row = _obj(raw)
        front = _obj(row.get("leaders"))
        record = {
            "round": _position(row.get("round")),
            "attempts": [
                key
                for key in _items(row.get("attempts"))
                if isinstance(key, str) and key in labels
            ],
            "leaders": {
                key: value
                for key in ("exact", "bounded")
                if isinstance(value := front.get(key), str) and value in labels
            },
            "providerFailures": len(_items(row.get("provider_errors"))),
        }
        if public:
            lanes = (
                "exact",
                "bounded",
                "structural",
                "pivot",
                "repair",
                "anchor",
                "explore",
                "refactor",
                "reinvent",
            )
            record["lanes"] = [
                slot["lane"]
                for slot in map(_obj, _items(_obj(row.get("plan")).get("slots")))
                if slot.get("lane") in lanes
            ]
        rounds.append(record)
    return rounds


def _planned_feedback(slot, names):
    parent = _identifier(slot.get("parent"), _ID)
    if not parent:
        return None
    cut = _obj(slot.get("cut"))
    route = _obj(slot.get("route"))
    component = _enum(
        cut.get("component") or slot.get("focus_component"),
        (
            "memory",
            "logic",
            "routing",
            "traffic",
        ),
    )
    evidence = [f"台账槽位建议以 {parent} 为规划依据"]
    if component:
        evidence.append(f"资源关注项 {component}")
    if cut.get("parent") == parent and isinstance(cut.get("node"), str):
        evidence.append(f"目标节点 {names.node((cut['node'], 1))}")
    if route.get("parent") == parent:
        stages = [
            names.node((stage, 1))
            for stage in _items(route.get("linked_stages"))
            if isinstance(stage, str)
        ]
        if stages:
            evidence.append(f"目标路径 {' → '.join(stages)}")
    return {"source": parent, "evidence": " · ".join(evidence)}


def _group(state, group, baseline_graph, names, audit, baseline):
    plan_by_slot = {
        (turn.get("round"), slot.get("id")): slot
        for turn in map(_obj, _items(state.get("rounds")))
        for slot in map(_obj, _items(_obj(turn.get("plan")).get("slots")))
        if type(turn.get("round")) is int and type(slot.get("id")) is int
    }
    graphs = {"original": baseline_graph}
    source_graphs = {"original"}
    earlier = {}
    attempts = []
    for value in _items(state.get("attempts")):
        row = _obj(value)
        key = _identifier(row.get("id"), _ID)
        if not key or key in graphs:
            continue
        parent = _identifier(row.get("parent"), _ID)
        round_number = _position(row.get("round"))
        slot_number = _position(row.get("slot"))
        usable_parent = parent in source_graphs and (
            parent == "original"
            or (
                round_number is not None
                and earlier[parent] is not None
                and earlier[parent] < round_number
            )
        )
        graph = _graph(
            row.get("graph"),
            row.get("evaluation"),
            names,
            objective=state.get("objective"),
        )
        attempt = {
            "id": key,
            "parent": parent,
            "round": round_number,
            "slot": slot_number,
            "category": _enum(row.get("category"), _CATEGORY) or "unknown",
            "reason": _failure_reason(row),
            **_metrics(row.get("evaluation"), names),
            "graph": graph[0],
            "changes": _diff(baseline_graph, graph, annotate=True),
            "parentChanges": _diff(graphs[parent], graph) if usable_parent else None,
            "usableParent": usable_parent,
        }
        slot_plan = plan_by_slot.get((round_number, slot_number), {})
        attempt["proposalEvidence"] = proposal_evidence(
            row, attempt["parentChanges"], slot_plan
        )
        hypothesis = _obj(row.get("proposal")).get("hypothesis") or row.get(
            "hypothesis"
        )
        attempt["proposalEvidence"]["topics"] = proposal_topics(hypothesis)
        feedback = _planned_feedback(slot_plan, names)
        if feedback:
            attempt["proposalEvidence"]["feedback"] = feedback
        duplicate = _identifier(row.get("duplicate_of"), _ID)
        if duplicate:
            attempt["duplicateOf"] = duplicate
        graphs[key] = graph
        earlier[key] = round_number
        if isinstance(row.get("graph"), dict):
            source_graphs.add(key)
        attempts.append(attempt)
    result = {
        **group,
        "locked": _identifier(_obj(state.get("locked")).get("id"), _ID),
        "retained": audit["retained"] if audit else None,
        "retainedCost": audit["retainedCost"] if audit else None,
        "audit": audit,
        "attempts": attempts,
        "rounds": _rounds(state, graphs, names.public),
    }
    rows = {"original": baseline}
    lock_policy = _obj(state.get("locked")).get("policy")
    policy = _enum(
        lock_policy or _obj(state.get("objective")).get("selection"),
        ("cheapest", "exact-preferred"),
    )
    for row in attempts:
        parent = row["parent"] if row["usableParent"] else None
        row["review"] = attempt_review(
            row,
            rows.get(parent),
            baseline,
            graphs[row["id"]],
            graphs.get(parent),
            baseline_graph,
            result,
            policy,
        )
        rows[row["id"]] = row
    result["evolution"] = build_evolution(result, baseline)
    result["research"] = group_research(state, names)
    return result


def _quality(objective, audit_pairs=None, dev_pairs=None, *, sample_unit="对帧"):
    limits = _obj(_obj(objective).get("quality_limits"))
    thresholds = {}
    for metric, field in zip(
        _ERROR,
        ("all_vs_original_mae", "pixel_vs_original_p99", "pixel_vs_original_max"),
    ):
        number = _number(limits.get(field))
        if number is None:
            number = _number(limits.get(metric))
        if number is not None:
            thresholds[metric] = number
    return {
        "thresholds": thresholds,
        "developmentPairs": dev_pairs,
        "auditPairs": _number(audit_pairs),
        "sampleUnit": sample_unit,
    }


_AUDIT_REASONS = {
    "locked and audit costs differ": "锁定评分与验收评分不一致",
    "locked cost differs from the independent measure": "锁定评分与验收评分不一致",
    "holdout quality failed": "独立留出未达到画质门槛",
    "frozen holdout quality gate failed": "独立留出未达到画质门槛",
    "locked exact track differs on holdout": "精确轨未达到留出逐像素一致",
}
_WORKFLOW_AUDIT_REASONS = {
    "cost_mismatch": "锁定评分与验收评分不一致",
    "quality_failed": "独立留出未达到画质门槛",
    "exact_required": "精确轨未达到留出逐像素一致",
    "inconsistent_exact": "声明逐像素一致的结果包含非零误差",
    "audit_execution_failed": "独立验收执行失败",
    "audit_interrupted": "验收结果未能写入台账",
    "retained_original": "台账记录验收后回退原版",
    "incomplete_evidence": "缺少可核对的独立验收记录",
}


def _workflow_audit(record, lock, baseline_cost, names):
    outcome, reason, fallback, cost = classify_acceptance(record, lock, baseline_cost)
    status = {
        "passed": "通过",
        "failed": "未通过",
        "execution_error": "执行失败",
        "interrupted": "执行失败",
        "unverified": "证据不足",
    }[outcome]
    return {
        **_metrics(record.get("evaluation"), names),
        "status": "回退" if fallback else status,
        "outcome": "execution_error" if outcome == "interrupted" else outcome,
        "reasonCode": reason,
        "fallback": fallback,
        "requiresExact": lock.get("require_exact") is True,
        "retained": _identifier(record.get("retained"), _ID),
        "retainedCost": cost,
        "pairs": positive_samples(record),
        "reason": _WORKFLOW_AUDIT_REASONS.get(reason),
    }


def _audit(evaluation, record, lock, names, retained, cost, pairs, *, archive=False):
    metrics = _metrics(evaluation, names)
    phase = record.get("status")
    failure = record.get("reason")
    reason = _AUDIT_REASONS.get(failure) if isinstance(failure, str) else None
    locked = _identifier(lock.get("id"), _ID)
    lock_cost = _number(lock.get("cost"))
    measured_cost = metrics["cost"]
    exact_required = lock.get("require_exact") is True
    fallback = locked not in (None, "original") and retained == "original"
    if phase in ("failed", "error", "interrupted"):
        outcome = "execution_error"
        reason = (
            "验收结果未能写入台账" if phase == "interrupted" else "独立验收执行失败"
        )
    elif archive and phase == "original" and locked == "original":
        outcome, reason = "skipped", "归档保留原版，未执行候选验收"
    elif reason:
        outcome = "failed"
    elif (
        lock_cost is not None
        and measured_cost is not None
        and lock_cost != measured_cost
    ):
        outcome, reason = "failed", "锁定评分与验收评分不一致"
    elif metrics["passes"] is False:
        outcome, reason = "failed", "独立留出未达到画质门槛"
    elif exact_required and metrics["exact"] is False:
        outcome, reason = "failed", "精确轨未达到留出逐像素一致"
    elif fallback:
        outcome, reason = "failed", "台账记录验收后回退原版"
    elif (
        phase == ("scored" if archive else "complete")
        and metrics["passes"] is True
        and lock_cost is not None
        and lock_cost == measured_cost
        and (not exact_required or metrics["exact"] is True)
        and locked is not None
        and locked == retained
    ):
        outcome = "passed"
    else:
        outcome, reason = "unverified", "缺少可核对的独立验收记录"

    status = {
        "passed": "通过",
        "failed": "未通过",
        "execution_error": "执行失败",
        "unverified": "证据不足",
        "skipped": "未执行",
    }[outcome]
    return {
        **metrics,
        "status": "回退" if fallback else status,
        "outcome": outcome,
        "fallback": fallback,
        "requiresExact": exact_required,
        "retained": retained,
        "retainedCost": _number(cost),
        "pairs": _number(pairs),
        "reason": reason,
    }


def _sample_indices(frames, scenes):
    chosen = {}
    for key in sorted(frames.files):
        match = re.fullmatch(r"([0-9]{3,})_scene", key)
        if not match:
            continue
        scene = str(frames[key].item())
        if scene in scenes and scene not in chosen:
            chosen[scene] = match[1]
    return chosen


def _images(path, groups, full_frame=None):
    # This is called only for an explicit, completed public archive.
    if not path.is_file():
        if full_frame:
            raise ValueError("selected archive does not contain preview frames")
        return
    import numpy as np

    with np.load(path, allow_pickle=False) as frames:
        indexes = _sample_indices(
            frames,
            (full_frame[1],)
            if full_frame
            else ("read_noise", "translation", "reveal", "flash"),
        )
        available = set(frames.files)
        found = False
        for group in groups:
            if full_frame and group["id"] != full_frame[0]:
                continue
            lock = group["locked"]
            attempt = next(
                (row for row in group["attempts"] if row["id"] == lock), None
            )
            candidates = []
            for scene, index in indexes.items():
                candidate = group["id"] if lock != "original" else "original"
                fields = {
                    "current": f"{index}_current",
                    "reference": f"{index}_reference",
                    "original": f"{index}_original",
                    "candidate": f"{index}_{candidate}",
                }
                if not set(fields.values()) <= available:
                    continue
                arrays = {key: frames[value] for key, value in fields.items()}
                height, width = arrays["original"].shape
                if any(
                    value.shape != (height, width)
                    or value.dtype.kind not in "ui"
                    or value.min() < 0
                    or value.max() > 1023
                    for value in arrays.values()
                ):
                    raise ValueError("unexpected 10-bit archive sample")
                # Use a center crop chosen independently of candidate output or error.
                crop_height, crop_width = (
                    (height, width)
                    if full_frame
                    else (min(height - 2, 24), min(width - 2, 24))
                )
                if crop_height <= 0 or crop_width <= 0:
                    continue
                y0, x0 = (height - crop_height) // 2, (width - crop_width) // 2
                arrays = {
                    key: value[y0 : y0 + crop_height, x0 : x0 + crop_width]
                    for key, value in arrays.items()
                }
                arrays["difference"] = np.abs(
                    arrays["candidate"].astype("int64")
                    - arrays["original"].astype("int64")
                )
                candidates.append(
                    {
                        "id": scene,
                        "label": _LABELS[scene],
                        "width": crop_width,
                        "height": crop_height,
                        "bitDepth": 10,
                        "errorGain": 32,
                        "crop": "full" if full_frame else "center",
                        "originX": x0,
                        "originY": y0,
                        "fullWidth": width,
                        "fullHeight": height,
                        "source": "synthetic-holdout",
                        **{
                            key: value.ravel().tolist() for key, value in arrays.items()
                        },
                    }
                )
            if candidates:
                found = True
                if attempt is not None:
                    attempt["images"] = candidates
                else:
                    group["images"] = candidates
        if full_frame and not found:
            raise ValueError("selected synthetic frame is unavailable")


def _verified_archive(path, previews):
    checks = {}
    for line in (path / "SHA256SUMS").read_text(encoding="utf-8").splitlines():
        digest, separator, name = line.partition("  ")
        if separator:
            checks[name] = digest

    def verified(name):
        file = path / name
        if sha256(file.read_bytes()).hexdigest() != checks.get(name):
            raise ValueError(f"archive checksum mismatch: {path.name}/{name}")
        return file

    manifest = _read(verified("manifest.json"))
    audit = _read(verified("audit.json"))
    frames = path / "audit_frames.npz"
    if previews and frames.is_file():
        verified("audit_frames.npz")
    return manifest, audit, frames, verified


def archive_case(stage, previews=False, full_frame=None):
    display, strategy = _STAGES[stage]
    path = _ARCHIVE / stage
    manifest, audit, frames, verified = _verified_archive(
        path, previews or full_frame is not None
    )
    if manifest.get("stage") != stage or audit.get("stage") != stage:
        raise ValueError(f"archive stage mismatch: {stage}")
    groups = _obj(audit.get("groups"))
    names = Names(public=True)
    baseline = baseline_graph = None
    result = []
    for group_id in _items(manifest.get("groups")):
        if not _identifier(group_id, _GROUP):
            raise ValueError(f"invalid archived group in {stage}")
        record = _obj(groups.get(group_id))
        state = _read(verified(f"ledgers/{group_id}.json"))
        actual_lock = _obj(record.get("locked"))
        if not record or actual_lock != state.get("locked"):
            raise ValueError(f"archived lock and audit differ in {stage}/{group_id}")
        if baseline is None:
            baseline, baseline_graph = _baseline(state, names)
        arm = re.sub(r"[0-9]+$", "", group_id)
        retained = "original" if record.get("fallback") else actual_lock.get("id")
        tested = _audit(
            record.get("assessment"),
            _obj(record.get("assessment")),
            actual_lock,
            names,
            _identifier(retained, _ID),
            record.get("retained_cost"),
            audit.get("frame_pairs"),
            archive=True,
        )
        tested["sampleUnit"] = "对帧"
        result.append(
            _group(
                state,
                {
                    "id": group_id,
                    "arm": arm,
                    "repeat": int(group_id[len(arm) :]),
                    "strategy": strategy if arm == "system" else "direct",
                },
                baseline_graph,
                names,
                tested,
                baseline,
            )
        )
    if not result:
        raise ValueError(f"no audited groups in {stage}")
    if previews or full_frame:
        _images(frames, result, full_frame)
    objective = _obj(manifest.get("objective"))
    development = _obj(objective.get("development"))
    # Public MATF sequences contain two frame pairs per scene sequence.
    count = _number(development.get("sequences_per_scene"))
    pairs = (
        2 * len(_items(development.get("scenes"))) * count
        if count is not None
        else None
    )
    quality = _quality(objective, audit.get("frame_pairs"), pairs)
    return {
        "id": stage,
        "title": f"MATF · {display}",
        "description": "同预算直接组与系统组配对对照",
        "stage": stage,
        "phase": "audited",
        "source": "MATF 独立验收归档（合成）",
        "model": None,
        "intent": "exploration",
        "selection": manifest.get("selection")
        if manifest.get("selection") in ("cheapest", "exact-preferred")
        else None,
        "budget": _numbers(manifest, ("rounds", "batch")),
        "baseline": baseline,
        "quality": quality,
        "review": case_review(baseline, quality, matf=True),
        "groups": result,
    }


_AUTO_PHASES = ("prepare", "search", "lock", "audit", "delivery")
_AUTO_STATES = ("prepared", "running", "blocked", "delivered")
_AUTO_REASONS = (
    "investigation_changed",
    "lead_research_changed",
    "research_inconclusive",
    "prestudy_changed",
    "provider_retries_exhausted",
    "provider_changed",
    "workflow_failed",
    "delivery_conflict",
    "interrupted",
    "guidance_changed",
    "provider_unavailable",
    "offline_provider_required",
    "request_changed",
    "delivery_invalid",
)
_AUTO_MODES = (
    "anchor",
    "repair_quality",
    "repair_structure",
    "pivot",
    "innovate",
    "converge",
)
_AUTO_DECISION_REASONS = (
    "no_lower_cost_exact_anchor",
    "low_cost_narrow_gate_failure",
    "localized_structure_failure",
    "repeated_development_gate",
    "recent_wasted_slots",
    "last_available_batch",
    "thin_quality_margin",
    "unexplored_output_mechanism",
    "protect_sample_exact_frontier",
    "joint_response_loss",
    "parameter_binding_test",
)
_AUTO_EVENTS = (
    "prepared",
    "started",
    "provider_attempt",
    "provider_result",
    "round_completed",
    "locking",
    "auditing",
    "delivering",
    "delivered",
    "blocked",
)
_AUTO_METRICS = (
    *_ERROR,
    "all_vs_original_mae",
    "pixel_vs_original_p99",
    "pixel_vs_original_max",
    "scene_vs_original_mae",
    "clean_scene_mae_regression",
    "static_region_mae_regression",
    "motion_region_mae_regression",
    "clean_static_mae_regression",
    "clean_motion_mae_regression",
    "motion_ghost_regression",
    "read_noise_rmse_vs_input_ratio",
    "output_max_delta",
    "probe_max_error",
    "static_min_response",
    "motion_max_retention",
    "static_reference_min_response",
    "moving_patch_min_low_response",
    "moving_patch_max_retention",
    "flash_max_response",
    "coarse_intervention_min_changed_pixels",
)
_AUTO_SCENE_METRICS = {
    "vs_original_mae": "scene_vs_original_mae",
    "clean_scene_mae_regression": "clean_scene_mae_regression",
    "static_region_mae_regression": "static_region_mae_regression",
    "motion_region_mae_regression": "motion_region_mae_regression",
    "motion_ghost_regression": "motion_ghost_regression",
}
_AUTO_PROBE_METRICS = (
    "output_max_delta",
    "static_reference_min_response",
    "moving_patch_min_low_response",
    "moving_patch_max_retention",
    "flash_max_response",
    "coarse_intervention_min_changed_pixels",
)
_AUTO_PROBES = (
    "flat_same",
    "flat_mild_reference",
    "motion_low",
    "motion_high",
    "flash",
    "edge_static",
    "edge_shifted",
    "ramp_opposite",
    "texture_static",
    "texture_mild_reference",
    "border_and_impulse",
)
_STRATEGIES = ("direct", "released", "planner-b", "planner-c", "autonomous", "research")
_UNREAD = object()


def read_autonomy(path, read):
    try:
        return read(path / "autonomy.json")
    except FileNotFoundError:
        return None


def _frozen_asset(raw):
    if type(raw) is bool:
        return raw
    if isinstance(raw, str) and re.fullmatch(r"[a-f0-9]{64}", raw):
        return True
    return None


def _autonomy_card(raw):
    card = _obj(raw)
    if type(card.get("version")) is not int or card["version"] != 1:
        return None
    quality = _obj(card.get("quality"))
    boundaries = _obj(card.get("boundaries"))
    rules = _obj(card.get("rules"))
    assets = _obj(card.get("assets"))
    development = _obj(card.get("development"))
    resolution = _obj(card.get("resourceResolution"))
    return {
        "budget": {
            key: _position(_obj(card.get("budget")).get(key))
            for key in ("rounds", "batch", "repeats", "totalSlots")
        },
        "mode": _enum(card.get("mode"), ("single", "comparison")),
        "intent": _enum(card.get("intent"), ("smoke", "exploration")),
        "selection": _enum(card.get("selection"), ("cheapest", "exact-preferred")),
        "provider": _enum(
            _obj(card.get("provider")).get("kind"), ("local", "openai-compatible")
        ),
        "costUnit": _enum(
            card.get("costUnit"),
            (
                "adapter-cost-proxy",
                "weighted_llvm_ir_proxy",
                "matf_arch_llvm_schedule_proxy_v1",
            ),
        ),
        "candidateScope": _enum(
            card.get("candidateScope"), ("matf-native-graph", "adapter-native-graph")
        ),
        "interface": {
            key: _position(_obj(card.get("interface")).get(key))
            for key in ("inputBits", "outputBits", "inputs")
        }
        if isinstance(card.get("interface"), dict)
        else None,
        "iq": {
            key: value
            for key in (
                "black_level",
                "input_bits",
                "gain_numerator",
                "gain_denominator",
            )
            if type(value := _number(_obj(card.get("iq")).get(key))) is int
        },
        "kernelParameters": [
            {"level": level, "t": parameter}
            for item in map(_obj, _items(card.get("kernelParameters")))
            if type(level := item.get("level")) is int
            and 0 <= level <= 3
            and type(parameter := _number(item.get("t"))) is int
        ],
        "allowedLevels": [
            level
            for level in _items(card.get("allowedLevels"))
            if type(level) is int and 0 <= level <= 3
        ],
        "resourceResolution": {
            key: _position(resolution.get(key)) for key in ("width", "height")
        },
        "development": {
            "sampleCount": _position(development.get("sampleCount")),
            "unit": _enum(development.get("unit"), ("frame_pairs", "samples")),
        },
        "groups": [
            {
                "id": group_id,
                "strategy": _enum(group.get("strategy"), _STRATEGIES),
                "baselineCost": _number(group.get("baselineCost")),
            }
            for group in map(_obj, _items(card.get("groups")))
            if (group_id := _identifier(group.get("id"), _GROUP))
        ],
        "quality": {
            "thresholds": _numbers(quality.get("thresholds"), _ERROR),
            "numericRules": [
                {
                    "key": key,
                    "value": number,
                    "direction": _enum(metric.get("direction"), ("min", "max")),
                }
                for metric in map(_obj, _items(quality.get("numericRules")))
                if (key := _enum(metric.get("key"), _AUTO_METRICS))
                and (number := _number(metric.get("value"))) is not None
            ],
        },
        "assets": {key: _frozen_asset(assets.get(key)) for key in ("iq", "quality")},
        "boundaries": {
            "modelMayReceiveCandidateSource": _bool(
                boundaries.get("modelMayReceiveCandidateSource")
            ),
            "development": _enum(
                boundaries.get("development"), ("development-evidence",)
            ),
            "holdout": _enum(boundaries.get("holdout"), ("never-sent",)),
        },
        "rules": {
            "providerAttemptsPerRound": _position(
                rules.get("providerAttemptsPerRound")
            ),
            "retention": _enum(rules.get("retention"), ("verify-or-original",)),
            "restart": _enum(rules.get("restart"), ("resume-frozen",)),
        },
    }


def _autonomy_gate(gate):
    measure = gate.get("measure")
    if not isinstance(measure, str):
        return None
    scope = _enum(gate.get("scope"), (*_SCENES, "probe", "overall"))
    probe = None
    parts = measure.split(".")
    if measure == "read_noise.rmse_vs_input_ratio":
        metric, scope = "read_noise_rmse_vs_input_ratio", "read_noise"
    elif len(parts) == 2 and parts[0] in _SCENES:
        metric, scope = _AUTO_SCENE_METRICS.get(parts[1]), parts[0]
    elif len(parts) == 2 and parts[0] == "probe":
        metric, scope = _enum(parts[1], _AUTO_PROBE_METRICS), "probe"
    elif len(parts) == 3 and parts[0] == "probe" and parts[1] in _AUTO_PROBES:
        metric, scope, probe = _enum(parts[2], _AUTO_PROBE_METRICS), "probe", parts[1]
    else:
        metric = _enum(measure, _AUTO_METRICS)
    observed = _number(gate.get("observed"))
    limit = _number(gate.get("limit"))
    if not metric or observed is None or limit is None:
        return None
    direction = _enum(gate.get("direction"), ("min", "max"))
    return {
        "metric": metric,
        "scope": scope,
        "probe": probe,
        "observed": observed,
        "limit": limit,
        "direction": direction,
        "margin": _number(observed - limit if direction == "min" else limit - observed)
        if direction
        else None,
    }


def _autonomy_decision(value, event_round, attempts):
    raw = _obj(value)
    if type(raw.get("version")) is not int or raw["version"] != 1:
        return None
    mode = _enum(raw.get("mode"), _AUTO_MODES)
    if not mode:
        return None
    refs = {
        attempt["id"]
        for attempt in attempts
        if attempt["round"] is not None and attempt["round"] < event_round
    } | {"original"}

    def ref(value):
        return value if isinstance(value, str) and value in refs else None

    def reasons(values):
        return list(
            dict.fromkeys(
                code
                for value in _items(values)
                if (code := _enum(value, _AUTO_DECISION_REASONS))
            )
        )

    slots = []
    for slot in map(_obj, _items(raw.get("slots"))):
        number = _position(slot.get("slot"))
        route = _enum(slot.get("mode"), _AUTO_MODES)
        if number and route:
            experiment = _obj(slot.get("experiment"))
            slots.append(
                {
                    "slot": number,
                    "mode": route,
                    "reference": ref(slot.get("parent_id")),
                    "reasons": reasons(slot.get("reason_codes")),
                    "focus": _enum(
                        experiment.get("focus_component"),
                        ("logic", "memory", "routing", "traffic"),
                    ),
                    "gates": [
                        detail
                        for gate in map(
                            _obj, _items(experiment.get("tightest_development_gates"))
                        )
                        if (detail := _autonomy_gate(gate)) is not None
                    ],
                }
            )
    evidence = _obj(raw.get("evidence"))
    return {
        "mode": mode,
        "reference": ref(raw.get("parent_id")),
        "reasons": reasons(raw.get("reason_codes")),
        "evidence": list(
            dict.fromkeys(
                reference
                for value in _items(evidence.get("attempt_ids"))
                if (reference := ref(value))
            )
        ),
        "frontier": {
            key: ref(evidence.get(key))
            for key in ("exact_anchor", "lowest_cost_pass", "lock_candidate")
        },
        "slots": slots,
    }


def autonomy_view(raw, groups=()):
    telemetry = _obj(raw)
    if type(telemetry.get("version")) is not int or telemetry["version"] != 1:
        return None
    execution = _enum(telemetry.get("execution"), _AUTO_STATES)
    card = _autonomy_card(telemetry.get("taskCard"))
    if not execution and not card:
        return None
    ledger = {group["id"]: group for group in groups}
    group_ids = set(ledger) | {group["id"] for group in (card or {}).get("groups", [])}
    events = []
    last_sequence = 0
    for raw in map(_obj, _items(telemetry.get("events"))):
        sequence = _position(raw.get("seq"))
        kind = _enum(raw.get("kind"), _AUTO_EVENTS)
        phase = _enum(raw.get("phase"), _AUTO_PHASES)
        if not sequence or sequence <= last_sequence or not kind:
            continue
        last_sequence = sequence
        group_id = _identifier(raw.get("group"), _GROUP)
        group_id = group_id if group_id in group_ids else None
        event_round = _position(raw.get("round"))
        retry = _position(raw.get("retry"))
        duration = _number(raw.get("durationMs"))
        event = {
            "seq": sequence,
            "kind": kind,
            "phase": phase,
            "group": group_id,
            "round": event_round,
            "retry": retry,
            "disposition": _enum(
                raw.get("disposition"), ("dispatching", "received", "transport_error")
            ),
            "durationMs": duration if duration is not None and duration >= 0 else None,
        }
        if kind == "provider_attempt" and group_id in ledger and event_round:
            decision = _autonomy_decision(
                _obj(raw.get("plan")).get("autonomy"),
                event_round,
                ledger[group_id]["attempts"],
            )
            if decision:
                event["decision"] = decision
        events.append(event)
    study, investigations, lead = {}, {}, {}
    if "leadResearch" in _obj(telemetry.get("taskCard")):
        from ispopt.workflow.lead import reports as lead_reports

        try:
            lead = lead_reports(telemetry)
        except (
            ValueError,
            KeyError,
            TypeError,
            IndexError,
            OverflowError,
            RecursionError,
        ):
            pass
    if "deepResearch" in _obj(telemetry.get("taskCard")):
        from ispopt.workflow.investigation import reports as research_reports

        try:
            investigations = research_reports(telemetry)
        except (
            ValueError,
            KeyError,
            TypeError,
            IndexError,
            OverflowError,
            RecursionError,
        ):
            pass
    if "prestudy" in _obj(telemetry.get("taskCard")):
        from ispopt.workflow.prestudy import reports

        try:
            study = reports(telemetry)
        except (ValueError, KeyError, TypeError, OverflowError, RecursionError):
            # Never forward an unchecked journal field to an offline page.
            pass
    return {
        "version": 1,
        "execution": execution,
        **({"prestudy": study} if study else {}),
        **({"investigation": investigations} if investigations else {}),
        **({"leadResearch": lead} if lead else {}),
        "reason": _enum(telemetry.get("reason"), _AUTO_REASONS),
        "card": card,
        "events": events,
    }


def workflow_case(path, ordinal, *, read=_read, autonomy_record=_UNREAD):
    metadata = read(path / "experiment.json")
    config = _obj(metadata.get("config"))
    matf = config.get("adapter") == "matf-arch" and metadata.get("task") == "matf-arch"
    phase = metadata.get("phase")
    names = Names(public=False)
    baseline = baseline_graph = None
    quality = {}
    groups = []
    for raw in _items(metadata.get("groups")):
        group = _obj(raw)
        group_id = _identifier(group.get("id"), _GROUP)
        if group_id is None:
            raise ValueError("invalid workflow group identifier")
        folder = path / "groups" / group_id
        state = read(folder / "state.json")
        objective = _obj(state.get("objective"))
        unit = objective.get("audit_sample_unit")
        if unit not in ("samples", "frame_pairs"):
            unit = (
                "frame_pairs"
                if metadata.get("task") == "matf-arch"
                or config.get("adapter") == "matf-arch"
                else "samples"
            )
        sample_unit = "对帧" if unit == "frame_pairs" else "个样本"
        audit = None
        if phase == "audited":
            try:
                record = read(folder / "audit.json")
            except FileNotFoundError:
                record = _obj(state.get("audit"))
            if record.get("status") in ("complete", "failed", "interrupted") and _obj(
                state.get("locked")
            ):
                audit = _workflow_audit(
                    record,
                    state["locked"],
                    _number(
                        _obj(_obj(state.get("baseline")).get("evaluation")).get("cost")
                    ),
                    names,
                )
                audit["sampleUnit"] = sample_unit
        if baseline is None:
            baseline, baseline_graph = _baseline(state, names)
            development = _obj(objective.get("development"))
            sequences = _position(development.get("sequences_per_scene"))
            scenes = _items(development.get("scenes"))
            dev_pairs = (
                len(scenes) * sequences * 2 if matf and scenes and sequences else None
            )
            quality = _quality(
                objective,
                audit["pairs"] if audit else None,
                dev_pairs,
                sample_unit=sample_unit,
            )
        arm = group.get("arm")
        strategy = group.get("strategy")
        groups.append(
            _group(
                state,
                {
                    "id": group_id,
                    "arm": arm if arm in ("single", "system", "direct") else "single",
                    "repeat": _number(group.get("repeat")),
                    "strategy": strategy if strategy in _STRATEGIES else None,
                },
                baseline_graph,
                names,
                audit,
                baseline,
            )
        )
    if not groups:
        raise ValueError("workflow has no groups")
    intent = config.get("intent")
    result = {
        "id": f"workflow-{ordinal}",
        "title": f"优化工作流 {ordinal}",
        "description": "本地流程记录 · 脱敏导出",
        "stage": None,
        "source": "本地工作流",
        "phase": phase
        if phase in ("search", "locking", "locked", "auditing", "audited")
        else None,
        "intent": intent if intent in ("smoke", "exploration") else None,
        "selection": config.get("selection")
        if config.get("selection") in ("cheapest", "exact-preferred")
        else None,
        "model": None,
        "budget": _numbers(config.get("budget"), ("rounds", "batch", "repeats")),
        "baseline": baseline,
        "quality": quality,
        "review": case_review(baseline, quality, matf=matf),
        "groups": groups,
    }
    if autonomy_record is _UNREAD:
        autonomy_record = read_autonomy(path, read)
    autonomy = autonomy_view(autonomy_record, groups)
    if autonomy:
        result["autonomy"] = autonomy
        for group in groups:
            study = autonomy.get("prestudy", {}).get(group["id"])
            if not study or not study["selected"]:
                continue
            events = _items(_obj(autonomy_record).get("events"))
            for event in map(_obj, events):
                if (
                    event.get("kind") != "round_completed"
                    or event.get("group") != group["id"]
                    or event.get("round") != 1
                ):
                    continue
                declared = _obj(event.get("prestudyDeclarations"))
                for row in group["attempts"]:
                    route = declared.get(row["id"])
                    if row["round"] == 1 and route in study["selected"]:
                        row["prestudyRoute"] = route
        card = autonomy["card"] or {}
        frozen_thresholds = _obj(card.get("quality")).get("thresholds")
        if isinstance(frozen_thresholds, dict):
            result["quality"]["thresholds"] = frozen_thresholds
        label = "脚本流程验收" if intent == "smoke" else "自主探索"
        mode = {"single": "单组", "comparison": "配对"}.get(card.get("mode"))
        result["title"] = (
            ("MATF · " if matf else "") + label + (f"（{mode}）" if mode else "")
        )
        result["source"] = "自主工作流 · 脱敏导出"
    return result


def dataset(stages=(), runs=(), *, previews=False, full_frame=None):
    if full_frame and (previews or runs or tuple(stages) != (full_frame[0],)):
        raise ValueError("full-frame export requires one selected archive stage")
    cases = [
        archive_case(
            stage, previews=previews, full_frame=full_frame[1:] if full_frame else None
        )
        for stage in dict.fromkeys(stages)
    ]
    cases.extend(workflow_case(Path(path), index) for index, path in enumerate(runs, 1))
    result = _dataset(cases)
    if full_frame:
        result["defaultGroup"] = full_frame[1]
    return result


def _dataset(cases):
    if not cases:
        raise ValueError("select one or more audited archive stages or workflow runs")
    first = cases[0]
    group = next(
        (row for row in first["groups"] if row["id"] == "system2"), first["groups"][0]
    )
    return {
        "version": 1,
        "defaultCase": first["id"],
        "defaultGroup": group["id"],
        "cases": cases,
    }


def available_archives():
    return [stage for stage in _STAGES if (_ARCHIVE / stage / "audit.json").is_file()]
