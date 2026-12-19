"""Render the public or explicitly private study projection as a research notebook."""

from math import isfinite
import re
from unicodedata import category


_ESCAPES = str.maketrans({char: f"&#{ord(char)};" for char in r"&<>[]()!*_~`|\$.:/@"})
_DECIMAL = re.compile(r"(?:0|[1-9][0-9]{0,19})", re.ASCII)
_STOPS = {
    "concluded": "已提交筛选结论",
    "fallback": "阶段失败或中断，已停止",
    "in_progress": "研究进行中",
    "stalled": "重复试验，停止继续推导",
    "step_limit": "已达局部试验步数上限",
}
_STEPS = {
    "understood": "完成原机制梳理",
    "modeled": "完成局部数学建模",
    "challenged": "提出竞争解释与证伪条件",
    "invented": "提出可检验的新原理",
    "reference_mismatch": "原源码与声明参考公式不符",
    "information_loss": "可见信号不足以区分参考输出",
    "decoder_violation": "重建式使用了可见信号以外的信息",
    "arithmetic_mismatch": "重建误差超过容差",
    "supported": "本次局部检查支持该路线",
    "duplicate": "重复的局部试验",
    "concluded": "记录筛选与后续试验",
    "invalid_response": "阶段响应无效",
    "transport_error": "调用失败",
    "interrupted": "调用中断",
    "completed": "完成",
}
_SOURCE = {
    "source_exhaustive": "对照源码，声明域已穷举",
    "source_sampled": "对照源码，声明域已采样",
    "reference_mismatch": "源码参考不符",
    "declared_subproblem": "基于声明的局部子问题",
}
_SCOPE = {"exhaustive_domain": "声明域穷举", "sampled_domain": "声明域确定性采样"}
_LEGACY = {
    "pending": "尚未开始",
    "in_progress": "预研进行中",
    "fallback": "预研停止",
    "ready": "已筛选路线",
    "no_selection": "完成预研，未筛选出路线",
    "shortlisted": "纳入候选清单",
    "rejected": "拒绝",
    "needs_revision": "需要修改假设",
    "contradicted": "出现算术反例",
    "invalid_claim": "算术主张无效",
    "advance": "建议继续",
    "reject": "建议拒绝",
    "revise": "建议修订",
    "exhaustive_domain": "声明域穷举",
    "sampled_domain": "声明域确定性采样",
    "counterexample": "发现反例",
}


def _obj(value):
    return value if isinstance(value, dict) else {}


def _list(value):
    return value if isinstance(value, list) else []


def _rows(value):
    return (row for row in _list(value) if isinstance(row, dict))


def _visible(value):
    # Flatten line breaks and remove controls that can conceal or reorder text.
    return " ".join(
        "".join(
            " " if char.isspace() else char
            for char in value
            if char.isspace() or category(char) not in ("Cc", "Cf", "Cs")
        ).split()
    )


def _text(value):
    return _visible(value).translate(_ESCAPES) if isinstance(value, str) else ""


def _code(value):
    if not isinstance(value, str) or not (value := _visible(value)):
        return ""
    if any(char in value for char in "`:@.") or ("<" in value and ">" in value):
        return _text(value)
    return f"`{value}`"


def _number(value):
    if type(value) is int and -(2**64) <= value <= 2**64:
        return str(value)
    if isinstance(value, str) and len(value) <= 20 and _DECIMAL.fullmatch(value):
        return value
    return ""


def _label(labels, value, default="未记录"):
    return labels.get(value, default) if isinstance(value, str) else default


def _ids(values):
    return "、".join(filter(None, map(_code, _list(values))))


def _bullets(lines, row, fields):
    for key, label in fields:
        value = _text(row.get(key))
        if value:
            lines.append(f"- {label} — {value}")


def _numbers(values):
    return ", ".join(filter(None, map(_number, _list(values))))


def _bindings(bindings):
    return "、".join(
        f"{_code(key)} 对应 {_text(value)}"
        for key, value in _obj(bindings).items()
        if _text(key) and _text(value)
    )


def _domain(domain):
    return "、".join(
        f"{_code(key)} ∈ {_code(f'[{_numbers(bounds)}]')}"
        for key, bounds in _obj(domain).items()
        if _text(key)
        and len(_list(bounds)) == 2
        and all(_number(value) for value in bounds)
    )


def _inputs(value):
    entries = [
        f"{_visible(key)}={_number(number)}"
        for key, number in _obj(value).items()
        if isinstance(key, str) and _number(number)
    ]
    return _code(", ".join(entries)) or "未记录"


def _coverage(checked, domain):
    count, size = _number(checked), _number(domain)
    if not count or not size:
        return "—"
    scope = "穷举" if count == size else "采样"
    return f"{count} / {size}（{scope}）"


def _errors(maximum, tolerance):
    actual, limit = _number(maximum), _number(tolerance)
    return f"{actual} / {limit}" if actual and limit else "—"


def _step_table(lines, steps):
    lines.extend(
        [
            "| 步骤 | 路线 | 局部结果 | 源码校对 | 检查点 / 声明域 | 观测最大误差 / 容差 | 重建最坏误差下界 |",
            "| --- | --- | --- | --- | --- | --- | --- |",
        ]
    )
    for step in steps:
        index = _number(step.get("index")) or "—"
        route = _text(step.get("id")) or "—"
        status = _label(_STEPS, step.get("status"))
        source = _label(_SOURCE, step.get("source"), "—")
        coverage = _coverage(step.get("checked"), step.get("domainSize"))
        errors = _errors(step.get("maxError"), step.get("tolerance"))
        lower_bound = _number(step.get("minimumWorstError")) or "—"
        lines.append(
            f"| {index} | {route} | {status} | {source} | {coverage} | {errors} | {lower_bound} |"
        )
    lines.append("")
    for step in steps:
        index = _number(step.get("index"))
        buckets = _number(step.get("buckets"))
        ambiguous = _number(step.get("ambiguousBuckets"))
        low_bits = _number(step.get("repairBits"))
        if not (index and buckets and ambiguous):
            continue
        note = f"- 第 {index} 步的可见信号分为 {buckets} 桶，其中 {ambiguous} 桶包含不同参考输出。"
        if low_bits:
            note += f" 单变量补位候选的最少位数为 {low_bits}，适用于已检查点。"
        if step.get("decoderViolation") is True:
            note += " 已观察到相同信号对应不同重建输出。"
        if ambiguous != "0" or low_bits or step.get("decoderViolation") is True:
            lines.append(note)
    if lines[-1]:
        lines.append("")


def _single_witness(lines, label, witness, reference_label, alternative_label):
    if not isinstance(witness, dict):
        return
    reference = _number(witness.get("reference")) or "未记录"
    alternative = _number(witness.get("alternative")) or "未记录"
    error = _number(witness.get("error")) or "未记录"
    lines.append(
        f"- {label} — 输入 {_inputs(witness.get('inputs'))}，{reference_label} {reference}，"
        f"{alternative_label} {alternative}，绝对差 {error}。"
    )


def _source_check(lines, source):
    if not source:
        return
    check = _obj(source.get("check"))
    lines.append(f"- 源码校对 — {_label(_SOURCE, source.get('status'))}。")
    if check:
        coverage = _coverage(check.get("checked"), check.get("domain_size"))
        lines.append(f"- 源码校对覆盖 — {coverage}。")
        _single_witness(
            lines, "源码反例", check.get("witness"), "原源码输出", "声明参考输出"
        )


def _understanding(lines, artifact):
    lines.extend(["#### 原机制与保留义务", ""])
    _bullets(lines, artifact, [("purpose", "研究目标")])
    for mechanism in _rows(artifact.get("mechanisms")):
        lines.extend(["", f"原始节点 {_code(mechanism.get('node')) or '未记录'}", ""])
        _bullets(
            lines,
            mechanism,
            [("role", "作用"), ("necessity", "保留理由"), ("evidence", "观察依据")],
        )
    for unknown in _list(artifact.get("unknowns")):
        if text := _text(unknown):
            lines.append(f"- 待确认 — {text}")
    lines.append("")


def _model(lines, artifact):
    lines.extend(["#### 局部数学律与适用域", ""])
    checks = _obj(artifact.get("source_checks"))
    for model in _rows(artifact.get("models")):
        identifier = model.get("id")
        lines.extend(
            [
                f"模型 {_code(identifier) or '未记录'} · 原始节点 {_code(model.get('node')) or '未记录'}",
                "",
            ]
        )
        _bullets(lines, model, [("law", "数学律")])
        if bindings := _bindings(model.get("bindings")):
            lines.append(f"- 变量绑定 — {bindings}")
        if domain := _domain(model.get("domain")):
            lines.append(f"- 声明域 — {domain}")
        if formula := _code(model.get("reference")):
            lines.append(f"- 参考公式 — {formula}")
        for invariant in _list(model.get("invariants")):
            if text := _text(invariant):
                lines.append(f"- 不变量 — {text}")
        if isinstance(identifier, str):
            _source_check(lines, _obj(checks.get(identifier)))
        lines.append("")


def _challenges(lines, artifact):
    lines.extend(["#### 设计假设与竞争解释", ""])
    for challenge in _rows(artifact.get("challenges")):
        lines.extend(
            [
                f"挑战 {_code(challenge.get('id')) or '未记录'} · 对应模型 {_code(challenge.get('model')) or '未记录'}",
                "",
            ]
        )
        _bullets(
            lines,
            challenge,
            [
                ("assumption", "关键假设"),
                ("rival", "竞争解释"),
                ("distinguishing_input", "辨别输入"),
                ("falsifier", "证伪条件"),
            ],
        )
        lines.append("")


def _inventions(lines, artifact):
    lines.extend(["#### 候选新原理", ""])
    for idea in _rows(artifact.get("ideas")):
        lines.extend(
            [
                f"路线 {_code(idea.get('id')) or '未记录'} · 对应挑战 {_code(idea.get('challenge')) or '未记录'}",
                "",
            ]
        )
        _bullets(
            lines,
            idea,
            [
                ("principle", "原理"),
                ("assumption", "成立条件"),
                ("eliminated_work", "拟消除的工作"),
                ("counterexample", "可能的反例"),
            ],
        )
        lines.append("")


def _pair_witness(lines, label, witness, field, field_label):
    if not isinstance(witness, dict):
        return
    left, right = _obj(witness.get("left")), _obj(witness.get("right"))
    signals = _numbers(witness.get("signals"))
    a = _number(left.get(field)) or "未记录"
    b = _number(right.get(field)) or "未记录"
    lines.append(
        f"- {label} — 两组输入的可见信号相同，为 {_code(f'[{signals}]') if signals else '未记录'}。"
        f" 输入甲 {_inputs(left.get('inputs'))} 的{field_label}为 {a}，"
        f"输入乙 {_inputs(right.get('inputs'))} 的{field_label}为 {b}。"
    )


def _representation(lines, evidence):
    if not evidence:
        return
    scope = _label(_SCOPE, evidence.get("scope"))
    lower_bound = _number(evidence.get("minimum_worst_error"))
    if lower_bound:
        lines.append(f"- 已检查点的重建最坏误差下界 — {lower_bound}（{scope}）。")
    _pair_witness(
        lines, "信号碰撞反例", evidence.get("witness"), "reference", "参考输出"
    )
    _pair_witness(
        lines,
        "重建依赖反例",
        evidence.get("decoder_violation"),
        "alternative",
        "重建输出",
    )
    for repair in _rows(evidence.get("repairs")):
        variable, bits = _code(repair.get("variable")), _number(repair.get("low_bits"))
        if variable and bits:
            lines.append(
                f"- 低位修复候选 — 给 {variable} 追加最低 {bits} 位，可区分已检查点中的参考碰撞。"
            )


def _trial(lines, entry, trial_number, retries):
    proposal, evidence = _obj(entry.get("proposal")), _obj(entry.get("evidence"))
    identifier = proposal.get("id")
    repeat = "（复试）" if isinstance(identifier, str) and identifier in retries else ""
    if isinstance(identifier, str):
        retries.add(identifier)
    lines.extend(
        [
            f"第 {trial_number} 项试验 · 路线 {_code(identifier) or '未记录'}{repeat}",
            "",
            f"- 本次判定 — {_label(_STEPS, evidence.get('status'))}。",
        ]
    )
    _bullets(
        lines,
        proposal,
        [
            ("principle", "试验原理"),
            ("assumption", "成立条件"),
            ("rival", "竞争解释"),
            ("prediction", "预期观测"),
            ("eliminated_work", "拟消除的工作"),
            ("counterexample", "预测的反例"),
        ],
    )
    if signals := _ids(proposal.get("signals")):
        lines.append(f"- 重建可见的信号 — {signals}")
    claim = _obj(proposal.get("claim"))
    for key, label in (("reference", "参考公式"), ("alternative", "重建公式")):
        if formula := _code(claim.get(key)):
            lines.append(f"- {label} — {formula}")
    _source_check(lines, _obj(evidence.get("source")))
    arithmetic = _obj(evidence.get("arithmetic"))
    if arithmetic:
        errors = _errors(arithmetic.get("max_error"), claim.get("tolerance"))
        lines.append(f"- 观测最大绝对误差 / 容差 — {errors}。")
        _single_witness(
            lines, "算术反例", arithmetic.get("witness"), "参考输出", "重建输出"
        )
    _representation(lines, _obj(evidence.get("representation")))
    lines.append("")


def _records(lines, records):
    render = {
        "understand": _understanding,
        "model": _model,
        "challenge": _challenges,
        "invent": _inventions,
    }
    retries, trial_number = set(), 0
    for record in _rows(records):
        phase = record.get("phase")
        proposal = _obj(record.get("proposal"))
        if isinstance(phase, str) and phase in render:
            render[phase](lines, _obj(record.get("artifact")))
        elif proposal.get("action") == "test":
            if not trial_number:
                lines.extend(["#### 辨别试验与修复", ""])
            trial_number += 1
            _trial(lines, record, trial_number, retries)
        elif proposal.get("action") == "conclude":
            lines.extend(["#### 筛选与下一项辨别试验", ""])
            _bullets(
                lines,
                proposal,
                [("reason", "筛选依据"), ("next_test", "下一项辨别试验")],
            )
            lines.append("")


def _deep(lines, reports):
    if not reports:
        lines.extend(["尚无深研轮次。", ""])
    for report in _rows(reports):
        turn = _number(report.get("round")) or "未记录"
        selected = _ids(report.get("selected")) or "无"
        lines.extend(
            [
                f"### 第 {turn} 轮深研",
                "",
                f"- 停止状态 — {_label(_STOPS, report.get('stop'))}。",
                f"- 入选路线 — {selected}。",
                "",
            ]
        )
        steps = list(_rows(report.get("steps")))
        if steps:
            _step_table(lines, steps)
        if isinstance(report.get("records"), list):
            _records(lines, report["records"])


def _legacy(lines, report):
    selected = _ids(report.get("selected")) or "无"
    lines.extend(
        [
            f"- 预研状态 — {_label(_LEGACY, report.get('status'))}。",
            f"- 入选路线 — {selected}。",
        ]
    )
    for stage in _rows(report.get("stages")):
        phase = _label(
            {"behavior": "行为归纳", "critique": "源码批判"}, stage.get("phase")
        )
        lines.append(f"- {phase} — {_label(_STEPS, stage.get('status'))}。")
    for route in _rows(report.get("routes")):
        identifier = _code(route.get("id")) or "未记录"
        verdict = _label(_LEGACY, route.get("verdict"))
        text = (
            f"- 路线 {identifier} — {verdict}，{_label(_LEGACY, route.get('status'))}。"
        )
        check = _obj(route.get("check"))
        if check:
            coverage = _coverage(check.get("checked"), check.get("domain_size"))
            text += (
                f" {_label(_LEGACY, check.get('status'))}，检查点 / 声明域 {coverage}。"
            )
        lines.append(text)
    lines.append("")


def _program(lines, proposal, evidence):
    target = _obj(proposal["target"])
    if target.get("kind") == "node":
        lines.append(f"- 原图节点 — {_code(target.get('node'))}")
        lines.append("- 定义域 — " + _domain(target.get("variables")))
    lines.append("- 输入绑定 — " + _bindings(target.get("bindings")))
    if evidence["status"] == "unavailable":
        lines.append("- 本次未测量 — " + _text(evidence.get("reason")))
    else:
        lines.append(
            f"- 最大绝对误差 / 容差 — {_errors(evidence['max_error'], proposal['tolerance'])}"
            f"，超差 {_number(evidence['violating_rows'])} 点。结论仅适用于已测输入。"
        )
        _single_witness(lines, "程序反例", evidence["witness"], "原版", "试验")
        if previous := _obj(evidence.get("comparison")):
            label = _code(previous.get("parent"))
            if previous.get("status") == "paired":
                lines.append(
                    f"- 与 {label} 逐点对照 — 修复 {_number(previous['fixed'])}，"
                    f"新增超差 {_number(previous['regressed'])}，仍超差 {_number(previous['still_failing'])}，"
                    f"持续通过 {_number(previous['both_pass'])}。"
                )
            else:
                lines.append(
                    f"- 与 {label} 无法配对 — 目标或容差有变，或上次缺少有效读数。"
                )
        if residuals := _obj(evidence.get("residuals")):
            panel = _label(
                {
                    "exhaustive_node_grid": "原版节点声明域穷举",
                    "sampled_node_grid": "原版节点声明域抽样",
                    "ordered_development_observations": "有序开发观测",
                },
                evidence.get("panel_type"),
            )
            lines.append(
                f"- 残差面板 — {panel}。均值 {_reading(residuals.get('mean_error'))}，"
                f"MAE {_reading(residuals.get('mae'))}，RMSE {_reading(residuals.get('rmse'))}。"
            )
    # Unavailable attempts may contain any text. Keep it inside a literal block.
    code = proposal.get("code")
    if type(code) is str:
        rows = [
            "".join(c if c.isprintable() else " " for c in row.expandtabs(4))
            for row in code.splitlines()
        ]
        longest = max(
            (len(m) for row in rows for m in re.findall(r"~+", row)), default=0
        )
        fence = "~" * max(3, longest + 1)
        lines.extend(["", "本次提交的实验程序", "", fence, *rows, fence])


def _reading(value):
    if type(value) is float and isfinite(value):
        return format(value, ".8g")
    if type(value) is dict and value.keys() == {"numerator", "denominator"}:
        numerator, denominator = (
            _number(value["numerator"]),
            _number(value["denominator"]),
        )
        if numerator and denominator:
            return numerator + "/" + denominator
    return _number(value) or "无读数"


def _intervention(lines, proposal, evidence):
    spec = _obj(proposal.get("spec"))
    lines.extend(
        [
            f"- 原图子图 — {_ids(spec.get('nodes'))}。干预 {_code(spec.get('intervene'))}，观察 {_code(spec.get('observe'))}。",
            "- 边界输入域 — " + _domain(spec.get("variables")),
            "- 观察效应为干预后减干预前，单位是观察节点的整数输出单位。",
        ]
    )
    if evidence.get("status") == "unavailable":
        lines.append("- 本次未测量 — " + _text(evidence.get("reason")))
        return
    if fit := _obj(evidence.get("fit")):
        lines.append(
            f"- 效应模型使用建模子集拟合。变量 {_code(fit.get('variable'))}，斜率 {_reading(fit.get('slope'))}，截距 {_reading(fit.get('intercept'))}。"
        )
    for key, title in (("modeling", "建模子集"), ("challenge", "未参与拟合的挑战子集")):
        result = _obj(evidence.get(key))
        if not result:
            continue
        lines.append(
            f"- {title} — 检查 {_reading(result.get('checked'))} 点、超差 {_reading(result.get('violations'))} 点。"
            f"基线最大绝对残差 {_reading(result.get('max_baseline_error'))}，效应最大绝对残差 {_reading(result.get('max_effect_error'))}。"
        )
        if direction := _obj(result.get("direction")):
            lines.append(
                f"  - 效应范围 {_numbers(result.get('effect_range'))}。输出下降 {_reading(direction.get('decreased'))} 点、"
                f"不变 {_reading(direction.get('unchanged'))} 点、上升 {_reading(direction.get('increased'))} 点。"
            )
        witness = _obj(_obj(result.get("worst")).get("effect"))
        if witness:
            lines.append(
                f"  - 最大效应残差位置 {_inputs(witness.get('inputs'))}。干预前 {_reading(witness.get('original'))}、干预后 {_reading(witness.get('intervened'))}，"
                f"预测效应 {_reading(witness.get('predicted_effect'))}、实际效应 {_reading(witness.get('observed_effect'))}。"
            )
    lines.append(
        "- 两个子集来自同一声明输入域，且显式边界在干预前后固定。独立留出没有参与。"
    )


def _registered_experiment(lines, experiment):
    import json

    if experiment:
        lines.append(f"- 预注册实验 — {_code(experiment.get('action'))}")
        fields = {k: v for k, v in experiment.items() if k != "action"}
        lines.append(
            "  - 预注册参数 — "
            + _text(json.dumps(fields, ensure_ascii=False, sort_keys=True))
        )


def _development_intervention(lines, proposal, evidence):
    spec = _obj(proposal.get("spec"))
    lines.append(f"- 开发干预回放 — {_code(spec.get('replay'))}")
    if evidence.get("status") == "unavailable":
        lines.append("- 本次未测量 — " + _text(evidence.get("reason")))
        return
    change = _obj(evidence.get("change"))
    node = _code(evidence.get("source_node"))
    target = _code(evidence.get("observation_node"))
    intervention = _label(
        {"fix": "固定输出为", "mask": "输出按位与掩码"}, change.get("kind")
    )
    lines.extend(
        [
            f"- 干预前，{node} 按原图计算。干预后，{node} {intervention} {_reading(change.get('value'))}。在 {target} 观察输出变化。",
            "- 预测输入绑定 — " + _bindings(spec.get("bindings")),
            f"- 预测式 — {_code(spec.get('prediction'))}。效应为干预后输出减干预前输出，绝对误差容差 {_reading(evidence.get('tolerance'))}。",
            "- 建模和挑战均使用开发序列。挑战序列未参与建模。",
        ]
    )
    splits = _obj(evidence.get("splits"))
    for split, label in (("development", "开发子集"), ("challenge", "挑战子集")):
        result = _obj(splits.get(split))
        if not result:
            continue
        lines.append(
            f"- {label} — 检查 {_reading(result.get('rows'))} 点，输出改变 {_reading(result.get('changed_rows'))} 点，"
            f"超差 {_reading(result.get('violating_rows'))} 点，最大绝对误差 {_reading(result.get('max_error'))}。"
        )
        if worst := _obj(result.get("worst") or result.get("witness")):
            position = _ids(
                [worst.get(key) for key in ("sequence", "frame", "block", "point")]
            )
            values = ""
            if "original" in worst and "changed" in worst:
                values = f"干预前 {_reading(worst['original'])}，干预后 {_reading(worst['changed'])}，"
            lines.append(
                f"  - 最大误差点 {position}，输入 {_inputs(worst.get('inputs'))}。"
                f"{values}实际效应 {_reading(worst.get('observed_effect'))}，预测效应 {_reading(worst.get('predicted_effect'))}，"
                f"残差 {_reading(worst.get('residual'))}。"
            )


def _attribution(lines, row):
    attribution = _obj(row.get("attribution"))
    if not attribution:
        return
    verdict = _label(
        {
            "consistent": "实施符合声明",
            "mismatch": "实施偏离声明",
            "unknown": "无法确认实施归因",
        },
        attribution.get("verdict"),
    )
    if controls_for := _ids(attribution.get("controls_for")):
        verdict = f"配对对照（用于 {controls_for}）"
    prototype = _label(
        {
            "matched": "原型局部表现一致",
            "different": "原型局部表现不同",
            "unavailable": "原型未能核对",
            "not_requested": "未要求核对原型",
        },
        attribution.get("prototype"),
    )
    lines.append(f"  - 结构归因 — {verdict} · {prototype}。")
    for check in _rows(attribution.get("checks")):
        observed = check.get("observed")
        result = (
            "观察到"
            if observed is True
            else "未观察到"
            if observed is False
            else "缺少可比图"
        )
        lines.append(
            f"  - 预期修改 {_code(check.get('node'))} · {_code(check.get('change'))} · {result}。"
        )
    if control := _obj(attribution.get("control")):
        lines.append(
            f"  - 同轮配对对照 {_code(control.get('candidate'))}，候选相对对照的总代价代理变化 {_reading(control.get('total_delta'))}。"
        )
    _bullets(lines, attribution, [("diagnosis", "排查线索"), ("next", "下一项验证")])


def _lead(lines, rounds, *, private):
    import json

    actions = {
        "hypothesis": "提出假设",
        "test": "数学试验",
        "probe": "开发观测分析",
        "program": "程序实验",
        "science": "科学试验",
        "intervene": "跨节点干预",
        "transfer": "复验跨项目经验",
        "review": "请求复核",
        "critique": "独立复核",
        "handoff": "提交工程试验",
        "abstain": "停止探索",
        "unknown": "调用未完成",
    }
    statuses = {
        **_STEPS,
        "recorded": "待验证假设",
        "unavailable": "缺少可用观测或表达式无效",
        "counterexample": "找到反例",
        "review_requested": "已请求复核",
        "endorsed": "审查员支持",
        "handed_off": "已交给工程验证",
        "abstained": "本轮无交接",
        "challenged": "审查员提出质疑",
    }
    sources = {
        **_SOURCE,
        "development_trace": "原版开发观测表",
        "development_intervention": "同输入开发干预回放",
        "graph_exhaustive": "原图子图声明边界域穷举",
        "graph_sampled": "原图子图声明边界域抽样",
    }
    for report in _rows(rounds):
        lines.extend(
            [
                f"### 第 {_number(report.get('round'))} 轮自主研究",
                "",
                "交给工程试验的记录 " + (_ids(report.get("selected")) or "无"),
                "",
            ]
        )
        records = (
            {r.get("id"): r for r in _rows(report.get("records"))} if private else {}
        )
        for step in _rows(report.get("steps")):
            role = "独立审查员" if step.get("role") == "reviewer" else "主研究员"
            action = step.get("action")
            lines.extend(
                [
                    f"#### {_code(step.get('id'))} · {role} · {_label(actions, action)}",
                    "",
                    f"- 本次结果 — {_label(statuses, step.get('status'))}",
                    f"- 引用记录 — {_ids(step.get('parents')) or '无'}",
                ]
            )
            if step.get("checked") is not None:
                lines.append(
                    f"- 检查范围 — {_label(sources, step.get('source'))} · {_number(step['checked'])} 点"
                )
            depth = _obj(step.get("depth"))
            if depth.get("kind") == "selection":
                lines.append(
                    f"- 比较关系 — 入选模型 {_code(depth.get('winner'))}、支持读数 {_code(depth.get('support'))}，"
                    f"竞争模型 {_code(depth.get('rival'))}、挑战读数 {_code(depth.get('challenge'))}。"
                )
                lines.append("- 局部读数用于选择工程试验。整图效果仍待测量。")
            if record := records.get(step.get("id")):
                proposal = _obj(record["proposal"])
                evidence = _obj(record["evidence"])
                _bullets(
                    lines,
                    proposal,
                    [
                        ("purpose", "试验目的"),
                        ("principle", "算法原理"),
                        ("observation", "原始观察"),
                        ("mechanism", "候选机制"),
                        ("model", "数学模型"),
                        ("assumption", "模型假设"),
                        ("prediction", "预期变化"),
                        ("falsifier", "反证条件"),
                        ("question", "审查问题"),
                        ("reason", "依据"),
                        ("risk", "潜在风险"),
                        ("next_test", "下一项验证"),
                    ],
                )
                if forecast := _obj(proposal.get("forecast")):
                    lines.append(
                        f"- 预先登记的工程目标 — {_code(forecast['metric'])} ≤ {_number(forecast['at_most']) or _text(str(forecast['at_most']))}"
                    )
                if proposal.get("nodes"):
                    lines.append(f"- 原图节点 — {_ids(proposal['nodes'])}")
                _registered_experiment(lines, _obj(proposal.get("experiment")))
                _bullets(
                    lines, _obj(proposal.get("selection")), [("reason", "选型理由")]
                )
                if action == "test":
                    claim = proposal["claim"]
                    lines.append(f"- 变量绑定 — {_bindings(proposal['bindings'])}")
                    lines.append("- 定义域 — " + _domain(claim["variables"]))
                    lines.extend(
                        [
                            f"- 原图节点 — {_code(proposal['node'])}",
                            f"- 参考式 / 替代式 — {_code(claim['reference'])} / {_code(claim['alternative'])}",
                            f"- 保留信号 — {_ids(proposal['signals'])}",
                            f"- 观测最大绝对误差 / 容差 — {_errors(evidence['arithmetic']['max_error'], claim['tolerance'])}",
                        ]
                    )
                    _source_check(lines, evidence["source"])
                    _single_witness(
                        lines,
                        "算术反例",
                        evidence["arithmetic"]["witness"],
                        "参考输出",
                        "重建输出",
                    )
                    _representation(lines, evidence["representation"])
                if action in ("program", "science"):
                    _program(lines, proposal, evidence)
                if action == "transfer" and (reused := _obj(evidence.get("reused"))):
                    _program(lines, {**proposal, **reused}, evidence)
                if action == "intervene":
                    if "replay" in _obj(proposal.get("spec")):
                        _development_intervention(lines, proposal, evidence)
                    else:
                        _intervention(lines, proposal, evidence)
                if action == "probe":
                    lines.append(
                        "- 试验定义 — "
                        + _text(json.dumps(proposal["spec"], ensure_ascii=False))
                    )
                    for key, label in (
                        ("reason", "限制"),
                        ("selected", "选定切片"),
                        ("full", "全表"),
                        ("excluded", "未选样本"),
                        ("blind_keys", "覆盖盲点"),
                        ("groups", "分组"),
                    ):
                        if key in evidence:
                            lines.append(
                                f"- {label} — "
                                + _text(json.dumps(evidence[key], ensure_ascii=False))
                            )
            lines.append("")
        if private and report.get("engineering"):
            lines.extend(
                [
                    "#### 本轮工程读数",
                    "",
                    "按实际父图计算资源变化。预测命中只说明这项指标达到预期，仍需核对实现与质量。",
                    "",
                ]
            )
            for row in _rows(report["engineering"]):
                verdict = _label(
                    {
                        "met": "达到预期",
                        "missed": "未达预期",
                        "unmeasured": "缺少可比读数",
                        "no_forecast": "无量化预测",
                    },
                    row["verdict"],
                )
                actual = (
                    "无读数" if row["actual"] is None else _text(str(row["actual"]))
                )
                target = _obj(row["forecast"])
                metric = _code(target.get("metric")) or "未指定指标"
                lines.append(
                    f"- {_code(row['candidate'])} · 父图 {_code(row.get('parent')) or '未记录'} · {metric} {actual} · {verdict} · {_code(row.get('category'))}"
                )
                _attribution(lines, row)
            lines.append("")


def markdown(study, *, private=False):
    """Render verified reports, including lead notebook data only when requested."""
    groups = _obj(_obj(study).get("groups"))
    lines = ["# 算法研究记录", "", "局部证据适用于各轮声明的输入域与已检查点。", ""]
    if not groups:
        lines.append("暂无已记录的研究组。")
    for identifier, report in groups.items():
        if not isinstance(report, dict):
            continue
        lines.extend([f"## 研究组 {_text(identifier) or '未记录'}", ""])
        if "leadResearch" in report:
            _lead(lines, _list(report["leadResearch"]), private=private)
        elif "investigation" in report:
            _deep(lines, _list(report["investigation"]))
        else:
            _legacy(lines, report)
    return "\n".join(lines).rstrip() + "\n"
