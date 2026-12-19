"""Render verified lead evidence for a local expert. No raw ledger, JS or network."""

from html import escape
import re

from .research_notebook import _visible


_STYLE = """
*{box-sizing:border-box}
:root{color-scheme:light;--ink:#18313b;--muted:#49616a;--rule:#d4dedf;--green:#05665c;--gold:#86511f}
body{margin:0;background:#f4f6f5;color:var(--ink);font:15px/1.65 system-ui,sans-serif;overflow-wrap:anywhere}
main{max-width:1160px;margin:auto;padding:clamp(14px,3vw,38px)}
header,section{margin:0 0 24px}header{border-top:4px solid var(--green);padding-top:18px}
h1,h2,h3,h4,p,dl,pre{margin:0}h1{font-size:clamp(26px,4vw,38px);line-height:1.35}
h2{font-size:22px;margin-top:22px}h3{font-size:17px;margin:18px 0 8px}h4{font-size:15px}
nav,.links{display:flex;gap:6px;flex-wrap:wrap;margin:9px 0}
a{color:var(--green);font-weight:600;text-underline-offset:3px}nav a,.links a{padding:1px 6px;border:1px solid var(--rule);border-radius:4px;background:white}
.notice{font-weight:600;color:var(--gold)}.muted,dt{color:var(--muted);font-size:13px}
.pair{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,360px),1fr));gap:12px}
article,details,.rationale{background:white;border:1px solid var(--rule);border-radius:8px;padding:14px 18px;min-width:0}
article{border-top:3px solid var(--green)}.rival{border-top-color:#b5773b}
details,.rationale{margin:8px 0}summary{cursor:pointer;font-weight:600}summary::marker{color:var(--green)}
:target{outline:3px solid #96bdb7;scroll-margin-top:12px}
dl{display:grid;grid-template-columns:minmax(72px,16%) minmax(0,1fr);gap:6px 12px;margin:9px 0}
dt,dd{margin:0}pre,code{white-space:pre-wrap;overflow-wrap:anywhere;font:13px/1.6 ui-monospace,monospace}
pre{padding:9px;background:#f4f7f6;border-radius:5px;margin:7px 0}
.metric{font-variant-numeric:tabular-nums;font-weight:600;color:var(--green);margin:7px 0}
.rival .metric{color:var(--gold)}.scroll{overflow-x:auto}table{width:100%;border-collapse:collapse;background:white;font-variant-numeric:tabular-nums}
th,td{padding:9px;text-align:left;vertical-align:top;border-bottom:1px solid var(--rule);min-width:7em}
th{font-size:13px;background:#e4eeec}td small{display:block;color:var(--muted)}
@media(max-width:500px){article,details,.rationale{padding:12px}dl{grid-template-columns:1fr;gap:1px}dt{margin-top:5px}}
@media print{nav{display:none}body{background:white}article,details,tr{break-inside:avoid}}
"""
_ACTIONS = {
    "hypothesis": "登记假设",
    "test": "数学检验",
    "probe": "开发观测",
    "program": "定点程序",
    "science": "数值原型",
    "transfer": "原型迁移复验",
    "intervene": "干预实验",
    "review": "请求审查",
    "critique": "独立审查",
    "handoff": "工程交接",
    "abstain": "停止交接",
    "unknown": "行动未完成",
}
_STATUS = {
    "recorded": "已登记",
    "supported": "局部支持",
    "counterexample": "发现反例",
    "unavailable": "不可测",
    "challenged": "被质疑",
    "endorsed": "审查支持",
    "handed_off": "已提交工程验证",
    "review_requested": "待复核",
    "abstained": "未交接",
}
_DIAGNOSIS = {
    "implementation_mismatch": "实现偏离声明",
    "implementation_unknown": "实现待确认",
    "quality_failed": "画质未通过",
    "quality_confounded": "对照画质不匹配",
    "forecast_missed": "成本或误差预测未命中",
    "cost_transfer": "成本转移",
    "gain_unisolated": "尚未分离改动收益",
    "no_net_gain": "总成本未下降",
    "control_not_beaten": "未优于同父对照",
    "paired_gain": "同父对照显示节省",
    "evaluation_failed": "评测失败",
    "duplicate": "重复候选",
    "invalid": "候选无效",
}


def _safe(value):
    if type(value) is str:
        return escape(_visible(value))
    if type(value) in (int, float):
        return escape(str(value))
    return "未记录"


def _facts(pairs):
    rows = "".join(
        f"<dt>{title}</dt><dd>{_safe(value)}</dd>"
        for title, value in pairs
        if value is not None
    )
    return f"<dl>{rows}</dl>" if rows else ""


def _link(group, identifier, known):
    if identifier not in known:
        return _safe(identifier)
    return f'<a href="#{group}-{identifier}">{identifier}</a>'


def _formula(proposal, evidence):
    try:
        return _project_formula(proposal.get("experiment", proposal), evidence)
    except (TypeError, KeyError, ValueError):
        return '<p class="muted">未能解析实验定义。</p>'


def _record(value):
    if type(value) is not dict:
        raise ValueError("expected experiment fields")
    return value


def _project_formula(plan, evidence):
    plan = _record(plan)
    claim = plan.get("claim", {})
    spec = _record(plan.get("spec", {}))
    model = _record(spec.get("model", {}))
    target = _record(plan.get("target", {}))
    claim = _record(claim)
    code = plan.get("code") or evidence.get("reused", {}).get("code")
    bindings = (
        plan.get("bindings") or target.get("bindings") or spec.get("bindings") or {}
    )
    limits = (
        claim.get("variables") or target.get("variables") or spec.get("variables") or {}
    )
    rows = []
    _record(limits)
    for alias, port in _record(bindings).items():
        if type(alias) is not str:
            raise ValueError("invalid experiment alias")
        if isinstance(port, list):
            references = []
            for reference in port:
                entry = _record(reference)
                if (
                    type(entry.get("node")) is not str
                    or type(entry.get("port")) is not int
                ):
                    raise ValueError("invalid experiment port")
                references.append(f"{entry['node']}[{entry['port']}]")
            port = ", ".join(references)
        elif type(port) is not str:
            raise ValueError("invalid experiment port")
        bounds = limits.get(alias)
        interval = ""
        if bounds is not None:
            if (
                type(bounds) is not list
                or len(bounds) != 2
                or any(type(n) is not int for n in bounds)
            ):
                raise ValueError("invalid experiment interval")
            interval = f" ∈ [{bounds[0]}, {bounds[1]}]"
        rows.append(f"{alias} → {port}{interval}")
    pairs = [
        ("参考式", claim.get("reference")),
        ("替代式", claim.get("alternative")),
        ("输入与取值域", " · ".join(rows) or None),
        ("干预面板", spec.get("replay")),
        ("干预节点", spec.get("intervene")),
        ("观察节点", spec.get("observe")),
        ("基线预测", model.get("baseline")),
        ("效应预测", spec.get("prediction") or model.get("effect")),
    ]
    body = _facts(pairs)
    if code:
        if type(code) is not str:
            raise ValueError("invalid experiment code")
        body += "<pre>" + escape(code) + "</pre>"
    return body


def _measurement(step, evidence):
    reading = step.get("depth") or {}
    pieces = []
    if reading.get("kind") == "measurement":
        sample = "挑战分区" if step["action"] == "intervene" else "比较域"
        discrepancy = (
            "已找到反例，显示最坏见证"
            if step["action"] == "test" and reading["violations"]
            else f"超差 {_safe(reading['violations'])} 点"
        )
        pieces.append(
            f'<p class="metric">{sample} {_safe(reading["rows"])} 点 · {discrepancy}'
            f" · 最大绝对误差 {_safe(reading['maxError'])} · 容差 {_safe(reading['tolerance'])}</p>"
        )
    if step.get("checked") is not None:
        pieces.append(
            f'<p class="muted">已检验 {_safe(step["checked"])} 点 · {_safe(step.get("source"))}</p>'
        )
    witness = evidence.get("witness") or evidence.get("arithmetic", {}).get("witness")
    if isinstance(witness, dict):
        pieces.append(
            _facts(
                [
                    (
                        "反例输入",
                        " · ".join(
                            f"{k}={v}" for k, v in witness.get("inputs", {}).items()
                        )
                        or None,
                    ),
                    ("参考输出", witness.get("reference")),
                    ("试验输出", witness.get("alternative")),
                ]
            )
        )
    if evidence.get("source") == "development_intervention":
        for name, label in (("development", "建模分区"), ("challenge", "挑战分区")):
            split = evidence["splits"][name]
            worst = split.get("worst") or split.get("witness") or {}
            pieces.append(
                f"<p>{label} · 输出改变 {_safe(split['changed_rows'])} / {_safe(split['rows'])} 点</p>"
            )
            pieces.append(
                _facts(
                    [
                        (
                            "最大误差点输入",
                            " · ".join(
                                f"{k}={v}" for k, v in worst.get("inputs", {}).items()
                            )
                            or None,
                        ),
                        ("最坏点原值", worst.get("original")),
                        ("干预后", worst.get("changed")),
                        ("预测变化", worst.get("predicted_effect")),
                        ("实际变化", worst.get("observed_effect")),
                        ("残差", worst.get("residual")),
                    ]
                )
            )
    return "".join(pieces)


def _engineering(rows):
    if not rows:
        return '<p class="muted">本轮尚无已封存的工程读数。</p>'
    table = []
    for row in rows:
        data = row.get("attribution") or {}
        control = data.get("control") or {}
        cost = data.get("deltas") or {}
        forecast = row.get("forecast") or {}
        diagnosis = data.get("diagnosis")
        if data.get("controls_for"):
            reason = "同父对照 · " + "、".join(data["controls_for"])
        else:
            reason = _DIAGNOSIS.get(diagnosis, "待核查")
        quality = (
            "样本逐位一致"
            if data.get("passes") and data.get("exact")
            else {True: "通过", False: "未通过"}.get(data.get("passes"), "未测")
        )
        edits = []
        for check in data.get("checks", []):
            state = {True: "已改", False: "未改"}.get(check.get("observed"), "未知")
            edits.append(
                f"{_safe(check.get('node'))} · {_safe(check.get('change'))} · {state}"
            )
        components = " · ".join(
            f"{k} {_safe(cost[k])}"
            for k in ("logic", "memory", "routing", "traffic")
            if cost.get(k) is not None
        )
        target = ""
        if forecast:
            target = f"{_safe(forecast['metric'])} ≤ {_safe(forecast['at_most'])}，实测 {_safe(row.get('actual'))}"
        table.append(
            f"<tr><td>{_safe(row.get('candidate'))}<small>实际父图 {_safe(row.get('parent'))}</small></td>"
            f"<td>{'<br>'.join(edits) or '未提供'}<small>原型 {_safe(data.get('prototype'))}</small></td>"
            f"<td>{quality}</td><td>{_safe(cost.get('total'))}<small>{components}</small></td>"
            f"<td>{_safe(control.get('candidate'))}<small>差值 {_safe(control.get('total_delta'))}</small></td>"
            f"<td>{_safe(reason)}<small>{_safe(diagnosis)}</small><small>{target}</small></td></tr>"
        )
    return (
        '<p class="muted">代价按候选减实际父图计算。同父对照列单独列出候选减对照的差值。负值表示节省。</p>'
        '<div class="scroll"><table><thead><tr><th>候选与实际父图</th><th>改动核对</th><th>开发画质</th>'
        "<th>总代价变化</th><th>同父对照</th><th>诊断与预测</th></tr></thead><tbody>"
        + "".join(table)
        + "</tbody></table></div>"
    )


def _turn(group, turn, known, records):
    number = turn["round"]
    steps = turn["steps"]
    handoff = records.get(steps[-1]["id"], {}).get("proposal", {}) if steps else {}
    selection = handoff.get("selection")
    history = {step["id"]: step for step in steps}
    section = [
        f'<section id="{group}-round-{number}"><h2>{group} · 第 {number} 轮</h2>',
        f'<p class="muted">{len(steps)} 项研究行动 · {len(turn.get("engineering", []))} 个工程候选</p>',
    ]
    if selection:
        section.append('<h3>共同输入上的竞争实验</h3><div class="pair">')
        for title, kind, idea, test in (
            ("入选", "winner", "winner", "support"),
            ("对照", "rival", "rival", "challenge"),
        ):
            i, t = selection[idea], selection[test]
            proposal = records[i]["proposal"]
            trial = records[t]
            reading = history[t]
            section.append(
                f'<article class="{kind}"><h4>{title} · {_safe(proposal["focus"])}</h4>'
                f'<div class="links">{_link(group, i, known)} → {_link(group, t, known)}</div>'
                + _facts(
                    [
                        ("原始观察", proposal["observation"]),
                        ("机制", proposal["mechanism"]),
                        ("数学模型", proposal["model"]),
                        ("假设", proposal["assumption"]),
                        ("反证条件", proposal["falsifier"]),
                    ]
                )
                + _formula(trial["proposal"], trial["evidence"])
                + _measurement(reading, trial["evidence"])
                + "</article>"
            )
        section.append(
            '</div><div class="rationale"><strong>选型理由</strong>'
            f"<p>{_safe(selection['reason'])}</p>"
            + _facts(
                [("风险", handoff.get("risk")), ("工程验证", handoff.get("next_test"))]
            )
            + "</div>"
        )
    elif turn["stop"] != "handoff":
        section.append(
            '<p class="notice">尚未交接工程试验。查看本轮最后行动和可用读数。</p>'
        )
    section.extend(
        [
            "<h3>工程读数与收益归属</h3>",
            _engineering(turn.get("engineering", [])),
            "<h3>研究行动与上游引用</h3>",
        ]
    )
    for step in steps:
        key = step["id"]
        record = records.get(key, {})
        proposal, evidence = record.get("proposal", {}), record.get("evidence", {})
        action = _ACTIONS.get(step["action"], "研究行动")
        status = _STATUS.get(step["status"], step["status"])
        parents = "".join(_link(group, p, known) for p in step["parents"])
        content = _facts(
            [
                ("研究目标", proposal.get("purpose")),
                ("原始观察", proposal.get("observation")),
                ("原理", proposal.get("principle")),
                ("数学模型", proposal.get("model")),
                ("设计假设", proposal.get("assumption")),
                ("预测", proposal.get("prediction")),
                ("反证条件", proposal.get("falsifier")),
                ("审查问题", proposal.get("question")),
                ("判断依据", proposal.get("reason")),
                ("未决原因", evidence.get("reason")),
                ("下一项验证", proposal.get("next_test")),
            ]
        )
        section.append(
            f'<details id="{group}-{key}"><summary>{key} · {action} · {_safe(status)}</summary>'
            + (f'<div class="links">依据 {parents}</div>' if parents else "")
            + content
            + _formula(proposal, evidence)
            + _measurement(step, evidence)
            + "</details>"
        )
    return "".join(section) + "</section>"


def document(study, *, private=False):
    """Require explicit local access and serialize only named fields from verified results."""
    groups = study.get("groups") if isinstance(study, dict) else None
    if private is not True or not groups or not isinstance(groups, dict):
        raise ValueError("private lead research is required")
    nav, sections = [], []
    for group, report in groups.items():
        if (
            not re.fullmatch(r"(?:single|system)-(?:0[1-9]|10)", group)
            or "leadResearch" not in report
        ):
            raise ValueError("private lead research is required")
        rounds = report["leadResearch"]
        known, records = set(), {}
        for turn in rounds:
            number = turn["round"]
            if type(number) is not int or not 1 <= number <= 20:
                raise ValueError("invalid research round")
            for step in turn["steps"]:
                key = step["id"]
                if not re.fullmatch(rf"r{number}a[1-9][0-9]?", key) or key in known:
                    raise ValueError("invalid research action")
                known.add(key)
            records.update({r["id"]: r for r in turn.get("records", [])})
            nav.append(
                f'<a href="#{group}-round-{number}">{group} · 第 {number} 轮</a>'
            )
            sections.append(_turn(group, turn, known, records))
    if not sections:
        raise ValueError("no lead research actions to review")
    return (
        '<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        """<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">"""
        f"<title>私有研究复盘</title><style>{_STYLE}</style></head><body><main><header>"
        '<h1>私有研究复盘</h1><p class="notice">仅限本机授权查看 · 含算法、公式与开发反例，请勿作为公开交付分发。</p>'
        '<p class="muted">局部结果只适用于已检验的输入域。局部支持不能证明整图等价。建模和挑战分区均属于开发集，与独立验收分开。代理成本不能直接推算芯片面积。</p>'
        + "<nav>"
        + "".join(nav)
        + "</nav></header>"
        + "".join(sections)
        + "</main></body></html>"
    )
