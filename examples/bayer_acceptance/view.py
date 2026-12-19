"""Render a self-contained Chinese report from the private Bayer acceptance record."""

from collections import defaultdict
from html import escape
from math import isfinite
import re


_DECISIONS = {
    "target_met": "验收通过",
    "area_shortfall": "预测降幅未达目标",
    "quality_failed": "画质未通过",
    "exact_required": "未达到逐位一致要求",
    "cost_mismatch": "复核预测成本不一致",
    "authorized_tradeoff": "授权例外通过，原标准未达",
    "retained_original": "保留原版",
    "predictor_failed": "面积预测失败",
    "incomplete": "验收未完成",
}

_IDENTITY_SOURCES = {
    "verified": "由预测报告验证",
    "partially_verified": "由预测报告部分验证",
    "configured": "来自配置",
}

_SPECIALISTS = {
    "false_color": "中性边缘伪色",
    "zipper": "拉链纹",
    "texture": "纹理与细节",
    "cfa_site": "CFA 实采位置",
    "border": "边界",
}

_REASONS = {
    "coverage": "专项覆盖不足",
    "ip_checks": "原 IP 检查未通过",
    "not_authorized": "无适用预授权",
    "below_profile": "低于档位门槛",
    "below_floor": "低于可放宽的最低门槛",
    "insufficient_saving": "预测降幅不足",
    "dominated": "被其他方案支配",
}

_STYLES = """
:root {
  color-scheme: light;
  --ink: #142932; --muted: #516571; --line: #d8e3e6; --bg: #eff4f5;
  --good: #136149; --bad: #9b3833; --warn: #704f1b; --paper: #fff;
  font: 16px/1.55 system-ui, -apple-system, 'PingFang SC', 'Microsoft YaHei', sans-serif;
}
* { box-sizing: border-box; }
body { margin: 0; background: var(--bg); color: var(--ink); }
main { width: min(72rem, 100% - 3rem); margin: 3.25rem auto; }
h1, h2, p { margin: 0; }
h1 { font-size: clamp(1.9rem, 4.5vw, 3.25rem); line-height: 1.06; font-weight: 670; }
h2 { font-size: 1.22rem; margin-bottom: .7rem; }
header { background: #172d37; color: #fff; border-radius: 1.1rem; padding: clamp(1.25rem, 4vw, 3rem); }
.hero-head { display: flex; align-items: flex-start; justify-content: space-between; gap: .8rem; flex-wrap: wrap; }
header p { color: #cbdde2; margin-top: .75rem; }
header .summary { color: #fff; border-left: 2px solid #afced5; padding-left: .7rem; }
.outcome { font-weight: 670; padding: .32rem .68rem; border-radius: .45rem; background: #f7e5bf; color: #563807; }
.outcome.good { background: #c7ecda; color: #0c513b; }
.kpis { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 1px; background: #526b75;
  border: 1px solid #526b75; margin: 1.45rem 0 0; border-radius: .65rem; overflow: hidden; }
.kpis div { min-width: 0; background: #203944; padding: .8rem 1rem; }
.kpis dt { color: #cbdde2; font-size: .88rem; }
.kpis dd { margin: .15rem 0 0; font-weight: 690; font-size: clamp(1.35rem, 4.1vw, 2.45rem); overflow-wrap: anywhere; }
section { margin-top: 1.15rem; background: var(--paper); padding: 1.2rem 1.45rem; border: 1px solid var(--line);
  border-radius: .8rem; }
.details { display: grid; grid-template-columns: repeat(auto-fit, minmax(10rem, 1fr)); gap: .7rem 1rem; margin: 0; }
.details dt { color: var(--muted); font-size: .85rem; }
.details dd { margin: .12rem 0 0; overflow-wrap: anywhere; }
.note { color: var(--muted); font-size: .87rem; margin: .6rem 0; }
.ip-alert { border-left: 3px solid #b65046; padding-left: .7rem; color: var(--bad); font-weight: 650; }
summary { color: var(--ink); cursor: pointer; font-weight: 625; padding: .5rem 0; }
.scroll { overflow-x: auto; }
.scroll:focus-visible { outline: 2px solid var(--good); outline-offset: 2px; }
table { width: 100%; border-collapse: collapse; }
th, td { padding: .58rem .65rem; text-align: left; border-bottom: 1px solid var(--line); overflow-wrap: anywhere; }
thead th { font-size: .82rem; color: var(--muted); background: #f3f7f8; }
tbody th { font-weight: 625; }
tbody tr:last-child > * { border-bottom: 0; }
.num { font-variant-numeric: tabular-nums; }
small { display: block; color: var(--muted); }
.portfolio .details { margin: .7rem 0 1rem; }
.portfolio th { min-width: 5rem; }
.portfolio tbody th small { font-weight: 400; }
.portfolio td strong { display: block; font-variant-numeric: tabular-nums; }
.portfolio .step { display: inline-block; margin-right: .75rem; }
.audit-profile { margin: .75rem 0; }
.good { color: var(--good); }
.bad { color: var(--bad); }
.warn { color: var(--warn); }
ul { padding-left: 1.35rem; margin: .5rem 0; }
li + li { margin-top: .4rem; }
code { font: .88em/1.5 ui-monospace, monospace; overflow-wrap: anywhere; }
@media (max-width: 38rem) {
  main { width: calc(100% - 1.15rem); margin: .8rem auto; }
  section, header { padding: 1rem; }
  .kpis { grid-template-columns: 1fr; }
  .kpis div { display: flex; justify-content: space-between; align-items: baseline; gap: .7rem; }
  .scroll table, .scroll tbody { display: block; }
  .scroll thead { position: absolute; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%); }
  .scroll tbody tr { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr));
    column-gap: .55rem; padding: .6rem 0; border-bottom: 1px solid var(--line); }
  .scroll tbody tr:last-child { border-bottom: 0; }
  .scroll tbody th { grid-column: 1 / -1; padding-bottom: .25rem; }
  .scroll tbody td, .scroll tbody th { border: 0; padding: .26rem 0; }
  .scroll tbody td::before { display: block; color: var(--muted); font-size: .77rem; content: attr(data-label); }
  .scroll tbody td[colspan] { grid-column: 1 / -1; }
}
@media print {
  body, section, header { background: #fff; color: #172d37; }
  header { border: 1px solid var(--line); }
  main { width: 100%; margin: 0; }
  .kpis div { background: #fff; }
  header p, header .summary, .kpis dt { color: var(--muted); }
  tr { break-inside: avoid; }
}
"""


def _text(value):
    """Render a report label without exposing a filesystem or URL path."""
    if not isinstance(value, str) or not value:
        return "—"
    if "/" in value or "\\" in value:
        return "（已隐藏）"
    return escape(value)


def _number(value, suffix=""):
    if type(value) is int:
        return f"{value:,d}{suffix}"
    if type(value) is float and isfinite(value):
        return f"{value:,.9g}{suffix}"
    return "—"


def _state(passed, *, required=True):
    if passed is None:
        return '<span class="warn">无数据</span>'
    if passed:
        return '<span class="good">通过</span>'
    if not required:
        return '<span class="warn">未达参考值</span>'
    return '<span class="bad">未通过</span>'


def _exact(value):
    return {True: "逐位一致", False: "存在像素差异"}.get(value, "—")


def _metric_label(name):
    if name == "psnr":
        return "主 PSNR"
    if name in ("psnr.R", "psnr.G", "psnr.B"):
        return f"{name[-1]} 通道 PSNR"
    group, _, variant = name.partition(".")
    label = _SPECIALISTS.get(group, "其他指标")
    if group == "zipper" and variant in ("x", "y"):
        return f"{label} · {variant.upper()} 切向"
    if group == "zipper" and variant == "diagonal":
        return f"{label} · 斜向切向"
    if group == "cfa_site" and re.fullmatch(r"[RGB]\.[01]{2}", variant):
        channel, phase = variant.split(".")
        return f"{label} · {channel}（行 {phase[0]}／列 {phase[1]}）"
    return label


def _area_details(report):
    baseline = report.get("baseline_area") or {}
    candidate = report.get("candidate_area") or {}
    area = report.get("area") or {}
    rows = [
        ("锁定候选", f"<code>{_text(report.get('locked_id'))}</code>"),
        ("最终保留", f"<code>{_text(report.get('retained_id'))}</code>"),
        ("候选预测降幅达标", _state(area.get("passed"))),
    ]
    for label, result in (("原版预测值", baseline), ("锁定候选预测值", candidate)):
        value = _number(result.get("value"))
        unit = _text(result.get("unit"))
        rows.append((label, value if unit == "—" else f"{value} {unit}"))
    for label, field in (
        ("预测工具", "tool"),
        ("工具版本", "tool_version"),
        ("计量约束", "constraints_id"),
        ("预测统计范围", "scope"),
    ):
        value = candidate.get(field) or baseline.get(field)
        if value:
            rows.append((label, _text(value)))
    baseline_identity = _IDENTITY_SOURCES.get(baseline.get("report_identity_source"))
    candidate_identity = _IDENTITY_SOURCES.get(candidate.get("report_identity_source"))
    if baseline_identity and baseline_identity == candidate_identity:
        rows.append(("预测报告身份来源", baseline_identity))
    else:
        if baseline_identity:
            rows.append(("原版报告身份来源", baseline_identity))
        if candidate_identity:
            rows.append(("候选报告身份来源", candidate_identity))
    entries = "".join(
        f"<div><dt>{label}</dt><dd>{value}</dd></div>" for label, value in rows
    )
    return (
        f'<section><h2>面积预测与版本</h2><dl class="details">{entries}</dl></section>'
    )


def _psnr_table(metrics, policy):
    rows = []
    for name in ("psnr", "psnr.R", "psnr.G", "psnr.B"):
        metric = metrics.get(name)
        if metric is None:
            continue
        if name == "psnr":
            scope = {"rgb_joint": "RGB 联合", "green": "绿色单平面"}.get(
                metric.get("scope"), "—"
            )
            label = f"主 PSNR · {scope}"
        else:
            label = _metric_label(name)
        reading = (
            "∞ <small>逐位一致</small>"
            if metric.get("exact")
            else _number(metric.get("db"), " dB")
        )
        required = metric.get("required", True)
        threshold = _number(policy.get("psnr_gt_db"), " dB")
        rule = f"&gt; {threshold}" if threshold != "—" else "—"
        if not required:
            rule += "<small>仅记录</small>"
        passed = (
            metric.get("passes")
            if metric.get("db") is not None or metric.get("exact")
            else None
        )
        rows.append(
            f"<tr role='row'><th scope='row' role='rowheader'>{label}</th>"
            f"<td data-label='最差值' class='num'>{reading}</td><td data-label='要求'>{rule}</td>"
            f"<td data-label='最差帧'>{_text(metric.get('worst_frame'))}</td>"
            f"<td data-label='判定'>{_state(passed, required=required)}</td></tr>"
        )
    if not rows:
        return '<p class="note">暂无 PSNR 数据。</p>'
    return _table("PSNR", ("指标", "最差值", "要求", "最差帧", "判定"), rows)


def _table(label, columns, rows):
    columns_html = "".join(f"<th scope='col'>{heading}</th>" for heading in columns)
    records = "".join(rows)
    return (
        f'<div class="scroll" tabindex="0" role="region" aria-label="{label}">'
        f"<table role='table'><thead><tr>{columns_html}</tr></thead>"
        f"<tbody role='rowgroup'>{records}</tbody></table></div>"
    )


def _reading(metric, name):
    value = _number(metric.get(f"{name}_10bit"))
    frame = metric.get(f"{name}_frame")
    return value if not frame else f"{value}<small>{_text(frame)}</small>"


def _specialist_table(metrics, policy):
    rows = []
    for group in _SPECIALISTS:
        for name in sorted(metrics):
            if name.split(".")[0] != group:
                continue
            metric = metrics[name]
            label = _metric_label(name)
            if metric.get("status") == "not_applicable":
                rows.append(
                    f"<tr role='row'><th scope='row' role='rowheader'>{label}</th>"
                    "<td colspan='5'>不适用</td></tr>"
                )
                continue
            coverage = _number(metric.get("support"))
            if metric.get("coverage") == "insufficient":
                coverage += '<small class="bad">覆盖不足</small>'
            limits = policy.get(group, {})
            p99_limit = _number(limits.get("p99_limit_10bit"))
            max_limit = _number(limits.get("max_limit_10bit"))
            rows.append(
                f"<tr role='row'><th scope='row' role='rowheader'>{label}</th>"
                f"<td data-label='最差 P99／帧' class='num'>{_reading(metric, 'p99')}</td>"
                f"<td data-label='最高峰值／帧' class='num'>{_reading(metric, 'max')}</td>"
                f"<td data-label='覆盖像素' class='num'>{coverage}</td>"
                f"<td data-label='上限 P99／峰值' class='num'>{p99_limit} / {max_limit}</td>"
                f"<td data-label='判定'>{_state(metric.get('passes'))}</td></tr>"
            )
    if not rows:
        return '<p class="note">暂无专项指标数据。</p>'
    return _table(
        "专项画质指标",
        ("指标", "最差 P99／帧", "最高峰值／帧", "覆盖像素", "上限 P99／峰值", "判定"),
        rows,
    )


def _reason(reason):
    match = re.fullmatch(r"insufficient support \((\d+) < (\d+)\)", reason)
    if match:
        return f"覆盖不足（{match[1]} 个，要求至少 {match[2]} 个）"
    match = re.fullmatch(r"(p99|max)_10bit exceeds ([0-9.+eE-]+)", reason)
    if match:
        stat = {"p99": "P99", "max": "峰值"}[match[1]]
        return f"{stat}超过 {match[2]}（10 位码值）"
    if re.fullmatch(r"(rgb_joint|green|R|G|B) PSNR must be > 50 dB", reason):
        return "PSNR 必须严格大于 50 dB"
    return "未达到验收条件"


def _failures(quality, *, original_standard=False):
    failures = quality.get("failures") or {}
    frames = failures.get("frames") or {}
    coverage = failures.get("coverage") or {}
    frame_metadata = {frame["id"]: frame for frame in quality.get("frames", [])}
    content = []
    heading = "原标准失败帧与覆盖缺口" if original_standard else "失败帧与覆盖缺口"
    for frame_id, metrics in frames.items():
        frame = frame_metadata.get(frame_id, {})
        details = " · ".join(
            _text(frame.get(field))
            for field in ("pattern", "scene")
            if frame.get(field)
        )
        detail_html = f"<small>{details}</small>" if details else ""
        issues = "".join(
            f"<li>{_metric_label(name)} · "
            + "；".join(_reason(reason) for reason in reasons)
            + "</li>"
            for name, reasons in metrics.items()
        )
        content.append(
            f"<li><code>{_text(frame_id)}</code>{detail_html}<ul>{issues}</ul></li>"
        )
    for name, reasons in coverage.items():
        issue = "；".join(_reason(reason) for reason in reasons)
        content.append(f"<li>{_metric_label(name)} · {issue}</li>")
    if failures.get("input"):
        content.append("<li>未提供可评估的帧。</li>")
    if content:
        return f"<section><h2>{heading}</h2><ul>" + "".join(content) + "</ul></section>"
    message = (
        "无失败帧或覆盖缺口。"
        if quality.get("passes") is True
        else "暂无可显示的验收记录。"
    )
    return f'<section><h2>{heading}</h2><p class="note">{message}</p></section>'


def _frame_table(quality):
    rows = []
    for frame in quality.get("frames", []):
        psnr = frame.get("metrics", {}).get("psnr", {})
        reading = "∞" if psnr.get("exact") else _number(psnr.get("db"), " dB")
        rows.append(
            f"<tr role='row'><th scope='row' role='rowheader'><code>{_text(frame.get('id'))}</code></th>"
            f"<td data-label='Bayer 相位'>{_text(frame.get('pattern'))}</td>"
            f"<td data-label='对照结果'>{_exact(frame.get('exact'))}</td>"
            f"<td data-label='主 PSNR' class='num'>{reading}</td>"
            f"<td data-label='逐帧画质'>{_state(frame.get('passes'))}</td></tr>"
        )
    if not rows:
        return ""
    table = _table(
        "验收样本", ("帧", "Bayer 相位", "对照结果", "主 PSNR", "逐帧画质"), rows
    )
    return f"<details><summary>展开验收样本 · {len(rows)} 帧</summary>{table}</details>"


def _quality_highlight(quality, policy):
    failures = quality.get("failures") or {}
    groups = defaultdict(set)
    failed_metrics = defaultdict(set)
    for frame_id, issues in failures.get("frames", {}).items():
        for name, reasons in issues.items():
            group = name.split(".")[0]
            groups[group].add(frame_id)
            for reason in reasons:
                match = re.fullmatch(r"(p99|max)_10bit exceeds [0-9.+eE-]+", reason)
                if match:
                    failed_metrics[group, match[1]].add(name)
            if group == "psnr":
                failed_metrics[group, "db"].add(name)
    if not groups:
        gaps = failures.get("coverage") or {}
        if gaps:
            return f"{len(gaps)} 项画质检查覆盖不足，例如{_metric_label(next(iter(gaps)))}。"
        return ""
    group = max(groups, key=lambda item: (len(groups[item]), item == "cfa_site", item))
    affected = len(groups[group])
    metrics = quality.get("metrics") or {}
    if group == "psnr":
        values = (
            metrics.get(name, {}).get("db") for name in failed_metrics[group, "db"]
        )
        observed = min((value for value in values if value is not None), default=None)
        limit = policy.get("psnr_gt_db")
        if observed is not None and limit is not None:
            return f"PSNR 最差 {_number(observed, ' dB')}，要求严格大于 {_number(limit, ' dB')}，{affected} 帧受影响。"
        return f"{affected} 帧未通过 PSNR 检查。"
    label = _metric_label(group)
    for stat, stat_label in (("max", "峰值"), ("p99", " P99")):
        values = (
            metrics.get(name, {}).get(f"{stat}_10bit")
            for name in failed_metrics[group, stat]
        )
        observed = max((value for value in values if value is not None), default=None)
        limit = policy.get(group, {}).get(f"{stat}_limit_10bit")
        if observed is not None and limit is not None:
            return f"{label}{stat_label} {_number(observed)}，允许 {_number(limit)}，{affected} 帧受影响。"
    return f"{label}检查未通过，{affected} 帧受影响。"


def _candidate_reason(code):
    if code in _REASONS:
        return _REASONS[code]
    if code.split(".")[0] in _SPECIALISTS or code in (
        "psnr",
        "psnr.R",
        "psnr.G",
        "psnr.B",
    ):
        return _metric_label(code)
    return "其他限制"


def _candidate_row(candidate, representatives, frontier_ids):
    candidate_id = candidate.get("id")
    profile = _text(candidate.get("profile"))
    marks = list(representatives.get(candidate_id, []))
    if candidate.get("frontier") is True or candidate_id in frontier_ids:
        marks.append("帕累托前沿")
    marks_html = "".join(f"<small>{mark}</small>" for mark in marks)
    strict = candidate.get("strict_passes")
    strict_label = {True: "原标准通过", False: "原标准未达"}.get(strict, "原标准未知")
    reasons = candidate.get("reasons") or []
    by_strict = (
        strict is True
        and candidate.get("eligible") is True
        and (candidate.get("authorized") is False or "not_authorized" in reasons)
    )
    if candidate.get("hard_passes") is False:
        admission = '<strong class="bad">硬拒绝</strong>'
    elif by_strict:
        admission = '<strong class="good">按严格标准可选</strong>'
        reasons = [
            reason
            for reason in reasons
            if reason not in ("not_authorized", "below_profile", "insufficient_saving")
        ]
    elif "not_authorized" in reasons:
        admission = '<strong class="warn">未获预授权</strong>'
    elif candidate.get("eligible") is True:
        admission = '<strong class="good">档位可选</strong>'
        if strict is False and candidate.get("profile") not in (None, "strict"):
            admission += "<small>放宽已获预授权</small>"
    else:
        admission = '<strong class="warn">档位不可选</strong>'
    reason_html = (
        "、".join(dict.fromkeys(_candidate_reason(reason) for reason in reasons)) or "—"
    )
    saving = _number(candidate.get("saving_pct"), "%")
    net = _number(candidate.get("net_saving_pct"), "%")
    reserve = _number(candidate.get("reserve_pp"), " 个百分点")
    extra = _number(candidate.get("extra_vs_strict_pp"), " 个百分点")
    if candidate.get("extra_vs_strict_pp") and candidate["extra_vs_strict_pp"] > 0:
        extra = "+" + extra
    metric = _metric_label(candidate.get("worst_psnr_metric") or "psnr")
    psnr = candidate.get("worst_psnr_db")
    reading = (
        "∞<small>逐位一致</small>"
        if psnr is None and "worst_psnr_db" in candidate
        else _number(psnr, " dB")
    )
    deficit = candidate.get("psnr_deficit_db")
    deficit_html = (
        f"<small>低于原门槛 {_number(deficit, ' dB')}</small>" if deficit else ""
    )
    return (
        f"<tr role='row'><th scope='row' role='rowheader'><code>{_text(candidate_id)}</code>"
        f"<small>档位 {profile}</small>{marks_html}</th>"
        f"<td data-label='开发集判定'>{admission}<small>{strict_label}</small></td>"
        f"<td data-label='最差 PSNR'><strong>{reading}</strong><small>{metric}</small>{deficit_html}</td>"
        f"<td data-label='预测降幅'><strong>{saving}</strong><small>相对严格代表 {extra}</small></td>"
        f"<td data-label='排序净值'><strong>{net}</strong><small>预留量 {reserve}</small></td>"
        f"<td data-label='限制或原因'>{reason_html}</td></tr>"
    )


def _frontier_steps(portfolio):
    steps = portfolio.get("steps") or []
    if not steps:
        return ""
    entries = []
    for step in steps:
        extra = _number(step.get("extra_saving_pp"), " 个百分点")
        loss = step.get("psnr_loss_db")
        change = (
            "逐位一致 → 有限 PSNR"
            if loss is None
            else f"PSNR 变化 {(-loss):+.3f} dB".replace("-", "−")
        )
        entries.append(
            f"<span class='step'><code>{_text(step.get('from_id'))} → {_text(step.get('to_id'))}</code>"
            f" · +{extra} · {change}</span>"
        )
    shortfall = portfolio.get("strict_shortfall_pp")
    gap = f"严格代表距原目标 {_number(shortfall, ' 个百分点')}。" if shortfall else ""
    return (
        f'<p class="note">{gap}前沿边际变化（各步相对上一候选）。{"".join(entries)}</p>'
    )


def _development_advice(portfolio, candidates):
    advice = portfolio.get("development_advice")
    if advice == "seek_new_structure":
        return (
            '<p class="note">开发建议：当前没有达到面积目标且落在可分析范围内的备选。'
            "可先保留严格版本，再探索不同的算法结构。</p>"
        )
    if advice != "repair_psnr_first":
        return ""
    candidate_id = portfolio.get("target_best_quality_id")
    candidate = next((row for row in candidates if row.get("id") == candidate_id), {})
    target = _number(portfolio.get("target_pct"), "%")
    headroom = _number(candidate.get("area_headroom_pp"), " 个百分点")
    repair = candidate.get("strict_sse_repair_pct")
    if not candidate_id or "—" in (target, headroom) or _number(repair) == "—":
        return ""
    return (
        f'<p class="note">开发建议：若要满足原标准，可先修复 <code>{_text(candidate_id)}</code>。'
        f"达到 {target} 仍有 {headroom}的预测面积余量，最紧张的帧或通道需把平方误差和"
        f"至少降低约 {repair:.2f}%。修复后仍需逐帧、逐通道复测。</p>"
    )


def _portfolio(report):
    portfolio = report.get("portfolio") or {}
    candidates = portfolio.get("candidates") or []
    if not candidates:
        return ""
    representatives = defaultdict(list)
    choices = []
    for field, label in (
        ("strict_best_id", "严格代表"),
        ("target_best_quality_id", "面积达标中画质优选"),
        ("max_saving_id", "硬约束内最大预测降幅"),
        ("selected_id", "实际锁定"),
    ):
        candidate_id = portfolio.get(field)
        if candidate_id:
            representatives[candidate_id].append(label)
        choices.append(
            f"<div><dt>{label}</dt><dd><code>{_text(candidate_id)}</code></dd></div>"
        )
    frontier_ids = set(portfolio.get("frontier_ids") or [])
    rows = [
        _candidate_row(candidate, representatives, frontier_ids)
        for candidate in candidates
    ]
    target = _number(portfolio.get("target_pct"), "%")
    table = _table(
        "开发集方案对照",
        ("方案与代表", "开发集判定", "最差 PSNR", "预测降幅", "排序净值", "限制或原因"),
        rows,
    )
    return (
        '<section class="portfolio"><h2>开发集方案对照</h2>'
        f'<p class="note">原面积目标 {target}。列表仅使用开发集。一次独立盲验只用于实际锁定候选。'
        "代表方案可包含未获预授权的候选。排序净值等于预测降幅减档位预留量。</p>"
        f'<dl class="details">{"".join(choices)}</dl>{_frontier_steps(portfolio)}'
        f"{_development_advice(portfolio, candidates)}{table}</section>"
    )


def _audit_profile(report, profile):
    if not profile:
        return ""
    floor = _number(profile.get("psnr_gt_db"), " dB")
    if profile.get("id") == "strict" and profile.get("min_saving_pct") == 0:
        saving = "严格档无额外面积门槛，项目目标以页首为准"
    else:
        saving = f"最低预测降幅 {_number(profile.get('min_saving_pct'), '%')}"
    reserve = _number(profile.get("reserve_pp"), " 个百分点")
    authorized = {True: "已预授权", False: "无预授权"}.get(
        profile.get("authorized"), "授权状态未知"
    )
    return (
        '<dl class="details audit-profile">'
        f"<div><dt>本次审批档位</dt><dd><code>{_text(profile.get('id'))}</code> · {authorized}</dd>"
        f"<dd>PSNR &gt; {floor} · {saving} · 预留量 {reserve}</dd></div>"
        f"<div><dt>原标准画质</dt><dd>{_state(report.get('strict_quality_passed'))}</dd></div>"
        f"<div><dt>锁定候选独立盲验</dt><dd>{_state(report.get('audit_passed'))}</dd></div>"
        f"<div><dt>审批条件</dt><dd>{_state(report.get('approval_met'))}</dd></div></dl>"
    )


def _fixture_comparison(report, fixture):
    comparison = report.get("fixture_comparison") or {}
    if not fixture or not comparison:
        return ""
    locked = _text(comparison.get("locked_id"))
    saving = _number(comparison.get("retained_saving_pct"), "%")
    target = _number(comparison.get("target_pct"), "%")
    psnr = _number(comparison.get("worst_psnr_db"), " dB")
    return (
        "<section><h2>配对合成对照</h2>"
        f"<p>未开放放宽档位的运行锁定 <code>{locked}</code>，通过原画质标准，"
        f"最差 PSNR 为 {psnr}，最终预测降幅 {saving}，低于 {target} 目标。"
        "两组运行各自仅对锁定候选做了一次独立盲验。</p>"
        '<p class="note">可用 Bayer demo 的 portfolio 与 portfolio-authorized 场景分别复现。</p></section>'
    )


def _header_summary(report, quality, policy, area, task):
    decision = report.get("decision")
    if decision == "target_met":
        return ""
    if decision == "authorized_tradeoff":
        floor = _number((report.get("active_profile") or {}).get("psnr_gt_db"), " dB")
        summary = f"锁定候选通过预授权档位的独立盲验（PSNR &gt; {floor}）。原要求未达。"
    elif decision == "quality_failed":
        summary = _quality_highlight(quality, policy)
        if report.get("ip_checks_passed") is False:
            summary += "原 IP 的额外检查未通过。"
        if not summary:
            summary = "锁定候选未通过独立画质验收。"
    elif decision == "area_shortfall":
        target = area.get("target_pct", task.get("target_reduction_pct"))
        saving = area.get("saving_pct")
        valid_values = all(
            type(value) in (float, int) and isfinite(value)
            for value in (target, saving)
        )
        if valid_values and target > saving:
            gap = _number(target - saving)
            summary = f"候选预测降幅比目标少约 {gap} 个百分点。"
        else:
            summary = "候选预测降幅低于冻结目标。"
    else:
        summary = {
            "exact_required": "锁定候选在独立样本上与原版输出存在逐位差异。",
            "cost_mismatch": "锁定时与独立复核得到的预测成本不一致。",
            "predictor_failed": "本次未取得可用于判定的面积预测结果。",
            "incomplete": "本次尚未形成完整的独立验收结论。",
        }.get(decision, "")
    if report.get("retained_id") == "original":
        summary += "已保留原版。"
    elif (
        decision in ("area_shortfall", "authorized_tradeoff")
        and report.get("retained_id")
        and report["retained_id"] == report.get("locked_id")
    ):
        summary += "已保留锁定候选。"
    return summary


def render_html(report: dict) -> str:
    """Render whitelisted acceptance fields as standalone HTML without I/O."""
    task = report.get("task") or {}
    area = report.get("area") or {}
    quality = report.get("quality") or {}
    policy = report.get("policy") or {}
    metrics = quality.get("metrics") or {}
    fixture = report.get("fixture") is True or report.get("scope") == "fixture"
    scope_label = "合成样本（fixture）" if fixture else "CModel 面积预测"
    outcome = _DECISIONS.get(report.get("decision"), "验收状态未知")
    outcome_class = " good" if report.get("target_met") is True else ""
    target = _number(area.get("target_pct", task.get("target_reduction_pct")), "%")
    saving = _number(area.get("saving_pct"), "%")
    retained = _number(report.get("retained_saving_pct"), "%")
    count = _number(quality.get("count"))
    bits = quality.get("bit_depth", policy.get("bit_depth"))
    raw_bits = task.get("raw_bit_depth", bits if task else None)
    bit_depth = (
        f"RAW {_number(raw_bits)} 位 → 输出 {_number(bits)} 位"
        if raw_bits is not None
        else f"输出 {_number(bits)} 位"
    )
    min_support = _number(policy.get("min_support"))
    active_profile = report.get("active_profile") or {}
    psnr_intro = (
        '<p class="note">下表保留原标准的逐帧 PSNR 判定。</p>' if active_profile else ""
    )
    summary = _header_summary(report, quality, policy, area, task)
    summary_html = f'<p class="summary">{summary}</p>' if summary else ""
    ip_alert = ""
    if (
        report.get("ip_checks_passed") is False
        and "原 IP 的额外检查未通过" not in summary
    ):
        ip_alert = '<p class="ip-alert">原 IP 的额外检查未通过。</p>'
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<title>Bayer 优化验收</title>
<style>{_STYLES}</style>
</head>
<body>
<main>
<header>
  <div class="hero-head"><h1>Bayer 优化验收</h1><span class="outcome{outcome_class}">{outcome}</span></div>
  <p>{scope_label} · 面积读数为预测值，未经过实际布局布线（P&amp;R）验证。</p>
  <dl class="kpis">
    <div><dt>目标降幅</dt><dd class="num">{target}</dd></div>
    <div><dt>锁定候选预测降幅</dt><dd class="num">{saving}</dd></div>
    <div><dt>最终保留预测降幅</dt><dd class="num">{retained}</dd></div>
  </dl>
  {summary_html}
</header>
{_area_details(report)}
{_fixture_comparison(report, fixture)}
<section><h2>独立验收画质</h2>
<p class="note">对照原版输出 · {count} 帧 · {bit_depth} · {_exact(quality.get("exact"))}</p>
{_audit_profile(report, active_profile)}
{ip_alert}
{psnr_intro}
{_psnr_table(metrics, policy)}
{_frame_table(quality)}</section>
<section><h2>Bayer 专项画质</h2>
<p class="note">P99 和峰值采用归一到 10 位的码值，取各帧最差。每项累计至少 {min_support} 个覆盖像素。
专项阈值为待校准的项目配置。</p>
{_specialist_table(metrics, policy)}</section>
{_failures(quality, original_standard=bool(active_profile))}
{_portfolio(report)}
</main>
</body>
</html>
"""
